from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import date, datetime
import http.cookiejar
import io
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Callable

import pandas as pd

try:
    import requests  # type: ignore
except ImportError:
    requests = None

NSE_HOME_URL = "https://www.nseindia.com"
NSE_QUOTE_URL = (
    "https://www.nseindia.com/api/NextApi/apiClient/GetQuoteApi"
    "?functionName=getSymbolData&marketType=N&series=EQ&symbol={symbol}"
)
NSE_SHP_MASTER_URL = (
    "https://www.nseindia.com/api/corporate-share-holdings-master"
    "?index=equities&symbol={symbol}"
)
SCREENER_URL = "https://www.screener.in/company/{symbol}/{suffix}"
NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/",
}


def _to_float(val) -> float | None:
    if val is None or val == "" or str(val).strip() in ("-", "N/A", "null", "None"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _normalize_nse_symbol(symbol: str, equity_overrides: dict[str, str] | None = None) -> str | None:
    """Resolve broker symbol to an NSE equity symbol; return None for BSE-only tickers."""
    sym = str(symbol).strip().upper()
    if equity_overrides and sym in equity_overrides:
        override = equity_overrides[sym].strip().upper()
        if override.endswith(".BO"):
            return None
        if override.endswith(".NS"):
            return override[:-3]
        return override
    if sym.endswith("-X") or sym.endswith(".BO"):
        return None
    if sym.endswith("-E") or sym.endswith(".NS"):
        return sym.rsplit(".", 1)[0].removesuffix("-E")
    return sym


class NseSession:
    """Thread-safe cookie-backed NSE HTTP client preferring requests.Session."""

    def __init__(self, timeout: int = 12):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._initialized = False
        if requests is not None:
            self._session = requests.Session()
            self._session.headers.update(NSE_HEADERS)
            self._opener = None
        else:
            self._session = None
            self._jar = http.cookiejar.CookieJar()
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(self._jar)
            )

    def _ensure_cookies(self) -> None:
        with self._lock:
            if self._initialized:
                return
            if self._session is not None:
                self._session.get(NSE_HOME_URL, timeout=self.timeout)
            else:
                req = urllib.request.Request(NSE_HOME_URL, headers=NSE_HEADERS)
                with self._opener.open(req, timeout=self.timeout):
                    pass
            self._initialized = True

    def get_text(self, url: str, referer: str | None = None) -> str:
        if "nseindia.com/api/" in url:
            self._ensure_cookies()
        headers = {"Referer": referer} if referer else {}
        if self._session is not None:
            resp = self._session.get(url, headers=headers, timeout=self.timeout)
            resp.raise_for_status()
            return resp.text
        req_headers = dict(NSE_HEADERS)
        req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers)
        with self._opener.open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")


def parse_nse_quote_json(payload: dict) -> dict:
    """Extract P/E, sector P/E, market cap, 52W range, and delivery % from NSE GetQuoteApi."""
    items = payload.get("equityResponse") or []
    if not items:
        return {}
    entry = items[0]
    meta = entry.get("metaData") or {}
    trade = entry.get("tradeInfo") or {}
    price_info = entry.get("priceInfo") or {}
    sec = entry.get("secInfo") or {}

    last_price = _to_float(trade.get("lastPrice")) or _to_float(meta.get("closePrice"))
    year_high = _to_float(price_info.get("yearHigh"))
    year_low = _to_float(price_info.get("yearLow"))
    pct_from_high = None
    if last_price and year_high and year_high > 0:
        pct_from_high = round((last_price - year_high) / year_high * 100.0, 2)

    mcap_raw = _to_float(trade.get("totalMarketCap"))
    mcap_cr = round(mcap_raw / 1e7, 1) if mcap_raw is not None else None

    symbol_pe = _to_float(sec.get("pdSymbolPe"))
    sector_pe = _to_float(sec.get("pdSectorPe"))

    return {
        "company_name": str(meta.get("companyName") or "").strip(),
        "isin": str(meta.get("isinCode") or meta.get("isin") or "").strip().upper(),
        "last_price": last_price,
        "pe": symbol_pe if (symbol_pe is not None and symbol_pe > 0) else None,
        "eps_negative": symbol_pe is not None and symbol_pe <= 0,
        "sector_pe": sector_pe if (sector_pe is not None and sector_pe > 0) else None,
        "industry": str(sec.get("basicIndustry") or "").strip(),
        "mcap_cr": mcap_cr,
        "year_high": year_high,
        "year_low": year_low,
        "pct_from_52w_high": pct_from_high,
        "delivery_pct": _to_float(trade.get("deliveryToTradedQuantity"))
        or _to_float(sec.get("deliveryTotradedQuantity")),
    }


def parse_nse_xbrl_shareholding(xml_text: str) -> dict:
    """Parse official SEBI/NSE XBRL XML for Promoter, FII, DII, and Public shareholding %."""
    root = ET.fromstring(xml_text)
    target_tag = "ShareholdingAsAPercentageOfTotalNumberOfShares"
    wanted_contexts = {
        "ShareholdingOfPromoterAndPromoterGroup_ContextI": "promoter_pct",
        "InstitutionsDomestic_ContextI": "dii_pct",
        "InstitutionsForeign_ContextI": "fii_pct",
        "NonInstitutions_ContextI": "public_pct",
    }

    out: dict[str, float] = {}
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag != target_tag:
            continue
        ctx = elem.attrib.get("contextRef", "")
        if ctx in wanted_contexts and elem.text:
            val = _to_float(elem.text.strip())
            if val is not None:
                # XBRL stores fractions (0.1597 -> 15.97%)
                pct = round(val * 100.0, 2) if val <= 1.0 else round(val, 2)
                out[wanted_contexts[ctx]] = pct
    return out


def _extract_num(txt: str | None) -> float | None:
    if not txt:
        return None
    m = re.search(r"-?[\d,]+\.?\d*", str(txt))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _is_financial_sector(industry: str | None) -> bool:
    ind = str(industry or "").lower()
    return any(
        k in ind
        for k in ("bank", "nbfc", "financial", "finance", "investment", "housing", "insurance")
    )


def parse_screener_html(html: str) -> dict:
    """Parse ROCE, ROE, 10Y/5Y/3Y/TTM Sales & Profit growth, D/E, and FCF from Screener HTML."""
    if not html or "ROCE" not in html or "No consolidated" in html:
        return {}

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    scr_company_name = ""
    if h1_m:
        scr_company_name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h1_m.group(1))).strip()

    ratios = re.findall(
        r'<li[^>]*>\s*<span class="name">\s*(.*?)\s*</span>.*?<span class="number">(.*?)</span>',
        html,
        re.S,
    )
    rmap = {
        re.sub(r"\s+", " ", k).strip(): re.sub(r"<.*?>|\s+", " ", v).strip()
        for k, v in ratios
    }

    tables = re.findall(r'<table class="ranges-table">(.*?)</table>', html, re.S)
    rng: dict[str, dict[str, float | None]] = {}
    for tbl in tables:
        th = re.search(r"<th[^>]*>(.*?)</th>", tbl, re.S)
        title = re.sub(r"<.*?>|\s+", " ", th.group(1)).strip() if th else ""
        rows = re.findall(r"<tr>\s*<td>(.*?)</td>\s*<td>(.*?)</td>", tbl, re.S)
        rng[title] = {
            re.sub(r"<.*?>|\s+", " ", k).strip(): _extract_num(re.sub(r"<.*?>|\s+", " ", v))
            for k, v in rows
        }

    de = None
    bs = re.search(r'<section id="balance-sheet".*?</section>', html, re.S)
    if bs:
        b_rows = re.findall(r'<tr[^>]*>\s*<td class="text"[^>]*>(.*?)</td>(.*?)</tr>', bs.group(0), re.S)
        b_vals: dict[str, float | None] = {}
        for lbl, rest in b_rows:
            clean_l = re.sub(r"<.*?>|\s+", " ", lbl).strip()
            tds = [re.sub(r"<.*?>|\s+", " ", v).strip() for v in re.findall(r"<td[^>]*>(.*?)</td>", rest, re.S)]
            if tds:
                b_vals[clean_l] = _extract_num(tds[-1])
        eq_cap = (b_vals.get("Equity Capital") or 0.0) + (b_vals.get("Reserves") or 0.0)
        borr = b_vals.get("Borrowings")
        if borr is None:
            for k, v in b_vals.items():
                if "Borrowings" in k:
                    borr = v
                    break
        if eq_cap > 0 and borr is not None:
            de = round(borr / eq_cap, 2)

    fcf_last = None
    cfo_neg5 = 0
    cf = re.search(r'<section id="cash-flow".*?</section>', html, re.S)
    if cf:
        c_rows = re.findall(r'<tr[^>]*>\s*<td class="text"[^>]*>(.*?)</td>(.*?)</tr>', cf.group(0), re.S)
        for lbl, rest in c_rows:
            clean_l = re.sub(r"<.*?>|\s+", " ", lbl).strip()
            tds = [
                _extract_num(re.sub(r"<.*?>|\s+", " ", v).strip())
                for v in re.findall(r"<td[^>]*>(.*?)</td>", rest, re.S)
            ]
            if "Free Cash Flow" in clean_l and tds:
                fcf_last = tds[-1]
            if "Operating Activity" in clean_l and tds:
                cfo_neg5 = sum(1 for x in tds[-5:] if x is not None and x < 0)

    sales = rng.get("Compounded Sales Growth", {})
    prof = rng.get("Compounded Profit Growth", {})
    roes = rng.get("Return on Equity", {})

    bv = _extract_num(rmap.get("Book Value"))
    cp = _extract_num(rmap.get("Current Price"))
    pb = round(cp / bv, 2) if (cp is not None and bv is not None and bv > 0) else None

    return {
        "scr_company_name": scr_company_name,
        "roce": _extract_num(rmap.get("ROCE")),
        "roe": _extract_num(rmap.get("ROE")),
        "scr_pe": _extract_num(rmap.get("Stock P/E")),
        "book_value": bv,
        "pb": pb,
        "sales_10y": sales.get("10 Years:"),
        "sales_5y": sales.get("5 Years:"),
        "sales_3y": sales.get("3 Years:"),
        "sales_ttm": sales.get("TTM:"),
        "profit_10y": prof.get("10 Years:"),
        "profit_5y": prof.get("5 Years:"),
        "profit_3y": prof.get("3 Years:"),
        "profit_ttm": prof.get("TTM:"),
        "roe_10y": roes.get("10 Years:"),
        "roe_5y": roes.get("5 Years:"),
        "de": de,
        "fcf": fcf_last,
        "cfo_neg5": cfo_neg5,
    }


def fetch_screener_yoy(
    nse_symbol: str,
    session: NseSession | None = None,
    html_fetcher: Callable[[str], str] | None = None,
) -> dict:
    """Fetch Screener.in public multi-year ROCE/ROE/CAGR/D-E/FCF metrics."""
    sess = session or NseSession()
    for suffix in ("consolidated/", ""):
        url = SCREENER_URL.format(symbol=urllib.parse.quote(nse_symbol), suffix=suffix)
        for attempt in range(2):
            try:
                html = html_fetcher(url) if html_fetcher else sess.get_text(url, referer="https://www.screener.in/")
                parsed = parse_screener_html(html)
                if parsed:
                    return parsed
                break
            except Exception as exc:
                if "429" in str(exc) and attempt == 0:
                    time.sleep(1.5)
                    continue
                break
    return {}


def fetch_symbol_fundamentals(
    nse_symbol: str,
    cached_entry: dict | None = None,
    quote_fetcher: Callable[[str], dict] | None = None,
    shp_master_fetcher: Callable[[str], list[dict]] | None = None,
    xbrl_fetcher: Callable[[str], str] | None = None,
    screener_fetcher: Callable[[str], dict] | None = None,
    session: NseSession | None = None,
) -> dict:
    """Fetch NSE quote metrics, 2 quarters of FII/DII XBRL, and Screener YoY endurance metrics."""
    sess = session or NseSession()
    result = dict(cached_entry or {})
    result["symbol"] = nse_symbol

    # 1. Quote metrics (P/E, Sector P/E, 52W High/Low, Delivery %, Market Cap)
    try:
        if quote_fetcher is not None:
            q_payload = quote_fetcher(nse_symbol)
        else:
            q_url = NSE_QUOTE_URL.format(symbol=urllib.parse.quote(nse_symbol))
            q_payload = json.loads(
                sess.get_text(
                    q_url,
                    referer=f"https://www.nseindia.com/get-quotes/equity?symbol={urllib.parse.quote(nse_symbol)}",
                )
            )
        quote_metrics = parse_nse_quote_json(q_payload)
        if quote_metrics:
            result.update(quote_metrics)
            result["quote_as_of"] = date.today().isoformat()
    except Exception:
        pass

    # 2. Shareholding pattern (Promoter, FII, DII + QoQ change via XBRL)
    try:
        if shp_master_fetcher is not None:
            filings = shp_master_fetcher(nse_symbol)
        else:
            shp_url = NSE_SHP_MASTER_URL.format(symbol=urllib.parse.quote(nse_symbol))
            filings = json.loads(sess.get_text(shp_url))

        if isinstance(filings, list) and filings:
            latest = filings[0]
            latest_q_date = str(latest.get("date") or "").strip()
            already_have_shp = bool(
                latest_q_date and result.get("shp_quarter") == latest_q_date and "fii_pct" in result
            )
            if not already_have_shp:
                xbrl_url = str(latest.get("xbrl") or "").strip()
                if xbrl_url:
                    xml_cur = xbrl_fetcher(xbrl_url) if xbrl_fetcher else sess.get_text(xbrl_url)
                    cur_shp = parse_nse_xbrl_shareholding(xml_cur)
                    if cur_shp:
                        result.update(cur_shp)
                        result["shp_quarter"] = latest_q_date

                        if len(filings) >= 2 and filings[1].get("xbrl"):
                            prev_url = str(filings[1]["xbrl"]).strip()
                            try:
                                xml_prev = xbrl_fetcher(prev_url) if xbrl_fetcher else sess.get_text(prev_url)
                                prev_shp = parse_nse_xbrl_shareholding(xml_prev)
                                if "fii_pct" in cur_shp and "fii_pct" in prev_shp:
                                    result["fii_qoq_pp"] = round(cur_shp["fii_pct"] - prev_shp["fii_pct"], 2)
                                if "dii_pct" in cur_shp and "dii_pct" in prev_shp:
                                    result["dii_qoq_pp"] = round(cur_shp["dii_pct"] - prev_shp["dii_pct"], 2)
                                if "promoter_pct" in cur_shp and "promoter_pct" in prev_shp:
                                    result["promoter_qoq_pp"] = round(
                                        cur_shp["promoter_pct"] - prev_shp["promoter_pct"], 2
                                    )
                            except Exception:
                                pass
                elif latest.get("pr_and_prgrp"):
                    prom = _to_float(latest.get("pr_and_prgrp"))
                    if prom is not None:
                        result["promoter_pct"] = prom
                        result["shp_quarter"] = latest_q_date
    except Exception:
        pass

    # 3. Multi-year YoY endurance metrics from Screener (skip in mocked unit tests unless requested)
    is_mocked = quote_fetcher is not None or shp_master_fetcher is not None
    scr_fresh = False
    if result.get("scr_as_of"):
        try:
            scr_age = (date.today() - datetime.strptime(result["scr_as_of"], "%Y-%m-%d").date()).days
            scr_fresh = scr_age < 7
        except ValueError:
            scr_fresh = False

    if (screener_fetcher is not None) or (not is_mocked and not scr_fresh):
        try:
            scr_data = (
                screener_fetcher(nse_symbol)
                if screener_fetcher is not None
                else fetch_screener_yoy(nse_symbol, session=sess)
            )
            if scr_data:
                result.update(scr_data)
                result["scr_as_of"] = date.today().isoformat()
        except Exception:
            pass

    return result


def load_fundamentals_cache(cache_path: str) -> dict[str, dict]:
    if not cache_path or not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        return data.get("symbols", {})
    except Exception:
        return {}


def save_fundamentals_cache(cache_path: str, symbols_data: dict[str, dict]) -> None:
    if not cache_path:
        return
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    payload = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "symbols": symbols_data,
    }
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def refresh_equity_fundamentals(
    holdings: pd.DataFrame,
    equity_overrides: dict[str, str] | None = None,
    cache_path: str = "data/cache/stock_fundamentals.json",
    max_workers: int = 3,
    fetcher: Callable[[str, dict | None], dict] | None = None,
) -> tuple[dict[str, dict], dict]:
    """Fetch and cache NSE quote metrics & FII/DII shareholding for Direct Equity rows."""
    cached = load_fundamentals_cache(cache_path)
    if holdings.empty:
        return cached, {"fetched": 0, "total": 0}

    eq_rows = holdings[holdings["asset_class"] == "Direct Equity"]
    if eq_rows.empty:
        return cached, {"fetched": 0, "total": 0}

    broker_to_nse: dict[str, str] = {}
    for sym in sorted(eq_rows["symbol"].astype(str).str.upper().unique()):
        nse_sym = _normalize_nse_symbol(sym, equity_overrides)
        if nse_sym:
            broker_to_nse[sym] = nse_sym

    unique_nse = sorted(set(broker_to_nse.values()))
    updated = dict(cached)
    fetched_count = 0
    shared_session = NseSession() if fetcher is None else None

    def _run_one(nse_sym: str) -> tuple[str, dict]:
        existing = cached.get(nse_sym)
        if fetcher is not None:
            return nse_sym, fetcher(nse_sym, existing)
        return nse_sym, fetch_symbol_fundamentals(
            nse_sym, cached_entry=existing, session=shared_session
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_one, s) for s in unique_nse]
        for fut in as_completed(futures):
            try:
                nse_sym, data = fut.result()
                if len(data) > 1:
                    updated[nse_sym] = data
                    fetched_count += 1
            except Exception:
                continue

    # Index by both NSE symbol and broker symbol for clean lookups
    by_broker = dict(updated)
    for broker_sym, nse_sym in broker_to_nse.items():
        if nse_sym in updated:
            by_broker[broker_sym] = updated[nse_sym]

    if updated:
        save_fundamentals_cache(cache_path, updated)

    return by_broker, {"fetched": fetched_count, "total": len(unique_nse)}


def assess_stock_signal(fund: dict | None, is_loss: bool, is_micro: bool) -> dict:
    """Compute a transparent quality + institutional flow score and portfolio action."""
    if not fund:
        return {
            "score": None,
            "verdict": "TAX-LOSS HARVEST" if (is_loss and is_micro) else ("PRUNE / REVIEW" if is_micro else "NO DATA"),
            "summary": "No NSE fundamental data",
        }

    score = 0
    tags: list[str] = []

    pe = _to_float(fund.get("pe"))
    sector_pe = _to_float(fund.get("sector_pe"))
    eps_neg = bool(fund.get("eps_negative"))

    pb = _to_float(fund.get("pb"))
    if pb is None:
        lp = _to_float(fund.get("last_price"))
        bv = _to_float(fund.get("book_value"))
        if lp is not None and bv is not None and bv > 0:
            pb = round(lp / bv, 2)
    is_fin = _is_financial_sector(fund.get("industry"))

    if eps_neg:
        score -= 2
        tags.append("NegEPS")
    elif pe is not None:
        if (sector_pe is not None and pe > sector_pe * 1.8) or pe > 65:
            score -= 1
            tags.append(f"Rich P/E {pe:.1f}")
        elif sector_pe is not None and pe <= sector_pe * 1.15:
            score += 1
            tags.append(f"P/E {pe:.1f}<=Sec {sector_pe:.1f}")
        else:
            tags.append(f"P/E {pe:.1f}")

    if is_fin and pb is not None:
        tags.append(f"P/B {pb:.2f}x")
        if pe is None and not eps_neg:
            if pb <= 1.8:
                score += 1
            elif pb > 4.5:
                score -= 1

    fii = _to_float(fund.get("fii_pct"))
    dii = _to_float(fund.get("dii_pct"))
    fii_q = _to_float(fund.get("fii_qoq_pp")) or 0.0
    dii_q = _to_float(fund.get("dii_qoq_pp")) or 0.0

    if fii is not None or dii is not None:
        inst_pct = (fii or 0.0) + (dii or 0.0)
        inst_q = fii_q + dii_q
        if inst_pct >= 15.0:
            score += 1
        if inst_q >= 0.30:
            score += 1
            tags.append(f"FII+DII {inst_pct:.1f}% (+{inst_q:.2f}pp)")
        elif inst_q <= -0.50:
            score -= 1
            tags.append(f"FII+DII {inst_pct:.1f}% ({inst_q:.2f}pp)")
        else:
            tags.append(f"FII+DII {inst_pct:.1f}%")

    deliv = _to_float(fund.get("delivery_pct"))
    if deliv is not None and deliv >= 45.0:
        score += 1

    prom = _to_float(fund.get("promoter_pct"))
    if prom is not None and prom >= 45.0:
        score += 1

    # Multi-year Modified Coffee Can Endurance (Screener YoY, sector-aware for Banks/NBFCs)
    roce = _to_float(fund.get("roce"))
    roe = _to_float(fund.get("roe"))
    s5 = _to_float(fund.get("sales_5y"))
    s10 = _to_float(fund.get("sales_10y"))
    p5 = _to_float(fund.get("profit_5y"))
    p10 = _to_float(fund.get("profit_10y"))
    de = _to_float(fund.get("de"))
    fcf = _to_float(fund.get("fcf"))
    cfo_neg5 = int(fund.get("cfo_neg5") or 0)
    is_fin = _is_financial_sector(fund.get("industry"))

    if is_fin and roe is not None:
        if roe >= 13.0:
            score += 1
        elif roe < 8.0:
            score -= 1
        p_best = p5 if p5 is not None else p10
        if p_best is not None and p_best >= 12.0:
            score += 1
        p_txt = f" | 5Y P {p_best:.0f}%" if p_best is not None else ""
        tags.append(f"ROE {roe:.1f}%{p_txt}")
    elif roce is not None:
        if roce >= 15.0:
            score += 1
        elif roce < 10.0:
            score -= 1
        s_best = s5 if s5 is not None else s10
        p_best = p5 if p5 is not None else p10
        if s_best is not None and s_best >= 12.0 and (p_best is None or p_best >= 10.0):
            score += 1
        elif s_best is not None and s_best < 5.0 and (p_best is not None and p_best < 5.0):
            score -= 1
        if de is not None and de > 1.0:
            score -= 1
        if fcf is not None and fcf > 0 and cfo_neg5 == 0:
            score += 1
        elif fcf is not None and fcf < 0 and cfo_neg5 >= 2:
            score -= 1
        s_txt = f" | S5Y {s_best:.0f}%" if s_best is not None else ""
        fcf_txt = f" | FCF {fcf:+.0f}Cr" if fcf is not None else ""
        tags.append(f"ROCE {roce:.1f}%{s_txt}{fcf_txt}")

    dd = _to_float(fund.get("pct_from_52w_high"))
    if dd is not None:
        if dd <= -35.0:
            score -= 1
        tags.append(f"52W {dd:+.0f}%")

    pct_200 = _to_float(fund.get("pct_vs_200dma"))
    if pct_200 is not None:
        if pct_200 >= 0.0:
            score += 1
            tags.append(f">200DMA {pct_200:+.1f}%")
        else:
            if pct_200 <= -10.0:
                score -= 1
            tags.append(f"<200DMA {pct_200:+.1f}%")

    if is_micro and is_loss:
        if score <= 0:
            verdict = "HARVEST / EXIT (Weak)"
        elif score >= 2:
            if pct_200 is not None and pct_200 < -3.0:
                verdict = "HOLD / WAIT FOR 200DMA (Quality Dip)"
            elif pct_200 is not None and pct_200 >= -3.0:
                verdict = "HOLD / CONSOLIDATE (>200DMA)"
            else:
                verdict = "HOLD / CONSOLIDATE (Quality Dip)"
        else:
            verdict = "REVIEW / TRIM (Mixed)"
    elif is_micro:
        verdict = "CONSOLIDATE / INVEST" if score >= 2 else "PRUNE / EXIT"
    else:
        verdict = "STRONG" if score >= 2 else ("WATCH / WEAK" if score <= 0 else "NEUTRAL")

    return {
        "score": score,
        "verdict": verdict,
        "summary": " | ".join(tags) if tags else "Limited NSE metrics",
    }


_INDEX_CSV_SLUGS = {
    "NIFTY 50": "ind_nifty50list.csv",
    "NIFTY NEXT 50": "ind_niftynext50list.csv",
    "NIFTY 100": "ind_nifty100list.csv",
}


def parse_nse_index_csv(csv_text: str) -> list[dict]:
    """Parse official NSE Archives / NiftyIndices constituent CSV rows."""
    out: list[dict] = []
    reader = csv.DictReader(io.StringIO(csv_text or ""))
    for row in reader:
        sym = str(row.get("Symbol") or "").strip().upper()
        if not sym or sym.startswith("DUMMY"):
            continue
        out.append({
            "symbol": sym,
            "company_name": str(row.get("Company Name") or sym).strip(),
            "industry": str(row.get("Industry") or "").strip(),
            "isin": str(row.get("ISIN Code") or "").strip().upper(),
            "last_price": 0.0,
            "year_high": 0.0,
            "year_low": 0.0,
            "pct_from_52w_high": None,
            "per_change_365d": None,
        })
    return out


def fetch_nse_index_constituents(
    index_name: str = "NIFTY 50",
    raw_json_text: str | None = None,
    session: NseSession | None = None,
) -> list[dict]:
    """Fetch live NSE index constituents with resilient archives/niftyindices CSV fallback."""
    idx_upper = index_name.strip().upper()
    if raw_json_text is None:
        slug = _INDEX_CSV_SLUGS.get(idx_upper, "ind_nifty50list.csv")
        csv_urls = [
            f"https://archives.nseindia.com/content/indices/{slug}",
            f"https://www.niftyindices.com/IndexConstituent/{slug}",
        ]
        # Try NSE JSON first only if available; cleanly fall back to official constituent CSVs on 404/redirect
        try:
            sess = session or NseSession()
            q = urllib.parse.quote(index_name)
            txt = sess.get_text(
                f"https://www.nseindia.com/api/equity-stockIndices?index={q}",
                referer="https://www.nseindia.com/market-data/live-equity-market",
            )
            if txt and '"data"' in txt:
                raw_json_text = txt
        except Exception:
            raw_json_text = None

        if raw_json_text is None:
            for c_url in csv_urls:
                try:
                    if requests is not None:
                        resp = requests.get(c_url, headers={"User-Agent": NSE_HEADERS["User-Agent"]}, timeout=12)
                        resp.raise_for_status()
                        csv_body = resp.text
                    else:
                        req = urllib.request.Request(c_url, headers={"User-Agent": NSE_HEADERS["User-Agent"]})
                        with urllib.request.urlopen(req, timeout=12) as r:
                            csv_body = r.read().decode("utf-8", errors="replace")
                    parsed_csv = parse_nse_index_csv(csv_body)
                    if parsed_csv:
                        return parsed_csv
                except Exception:
                    continue
            raise RuntimeError(f"Unable to fetch {index_name} constituents from NSE or NiftyIndices CSV.")

    payload = json.loads(raw_json_text or "{}")
    rows = payload.get("data") or []
    idx_upper = index_name.strip().upper()
    out: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        sym = str(r.get("symbol") or "").strip().upper()
        if not sym or sym == idx_upper:
            continue
        try:
            ltp = float(r.get("lastPrice") or 0.0)
        except (TypeError, ValueError):
            ltp = 0.0
        try:
            hi_52 = float(r.get("yearHigh") or 0.0)
        except (TypeError, ValueError):
            hi_52 = 0.0
        try:
            lo_52 = float(r.get("yearLow") or 0.0)
        except (TypeError, ValueError):
            lo_52 = 0.0
        try:
            chg_365d = float(r.get("perChange365d")) if r.get("perChange365d") not in (None, "", "-") else None
        except (TypeError, ValueError):
            chg_365d = None
        pct_from_hi = round((ltp - hi_52) / hi_52 * 100.0, 2) if (ltp > 0 and hi_52 > 0) else None
        meta = r.get("meta") if isinstance(r.get("meta"), dict) else {}
        out.append({
            "symbol": sym,
            "company_name": str(meta.get("companyName") or r.get("companyName") or sym).strip(),
            "industry": str(meta.get("industry") or "").strip(),
            "last_price": round(ltp, 2) if ltp > 0 else 0.0,
            "year_high": round(hi_52, 2) if hi_52 > 0 else 0.0,
            "year_low": round(lo_52, 2) if lo_52 > 0 else 0.0,
            "pct_from_52w_high": pct_from_hi,
            "per_change_365d": round(chg_365d, 2) if chg_365d is not None else None,
        })
    out.sort(key=lambda x: (x["pct_from_52w_high"] if x["pct_from_52w_high"] is not None else 999.0, x["symbol"]))
    return out
