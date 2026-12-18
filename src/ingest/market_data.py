from datetime import datetime
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Callable

import pandas as pd

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=1y&interval=1d"
DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-advisor/1.0)"}


def _normalize_scheme_name(name: str) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(name).upper()).strip()


def _clean_isin(val) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip().upper()
    if s in ("", "NONE", "NAN", "N/A", "-"):
        return ""
    return s


def is_mutual_fund_row(row: pd.Series) -> bool:
    """Identify MF rows accurately, including Gold/Silver FOFs categorized as Gold & Silver."""
    plan = str(row.get("plan_type", "N/A")).strip()
    asset = str(row.get("asset_class", "")).strip()
    return plan in ("Direct", "Regular") or "MF" in asset


def parse_amfi_nav_all(
    raw_text: str,
) -> tuple[dict[str, tuple[float, str]], dict[str, tuple[float, str]], dict[str, tuple[float, str]]]:
    """Parse AMFI NAVAll.txt into lookup maps by ISIN, scheme code, and normalized name."""
    by_isin: dict[str, tuple[float, str]] = {}
    by_code: dict[str, tuple[float, str]] = {}
    by_name: dict[str, tuple[float, str]] = {}

    for line in raw_text.splitlines():
        parts = [p.strip() for p in line.split(";")]
        if len(parts) >= 8:
            code, isin_growth, isin_reinv, scheme_name, _plan, _option, nav_str, nav_date = parts[:8]
        elif len(parts) >= 6:
            code, isin_growth, isin_reinv, scheme_name, nav_str, nav_date = parts[:6]
        else:
            continue
        try:
            nav = float(nav_str)
        except ValueError:
            continue
        if nav <= 0:
            continue

        entry = (nav, nav_date)
        if code:
            by_code[code] = entry
        for isin in (isin_growth, isin_reinv):
            cleaned = _clean_isin(isin)
            if len(cleaned) >= 10:
                by_isin[cleaned] = entry
        norm_name = _normalize_scheme_name(scheme_name)
        if norm_name and norm_name not in by_name:
            by_name[norm_name] = entry

    return by_isin, by_code, by_name


def parse_amfi_isin_to_code(raw_text: str) -> dict[str, str]:
    """Extract ISIN -> AMFI Scheme Code mapping from NAVAll.txt."""
    isin_map: dict[str, str] = {}
    for line in raw_text.splitlines():
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 6:
            continue
        code, isin_growth, isin_reinv = parts[:3]
        if not code:
            continue
        for isin in (isin_growth, isin_reinv):
            cleaned = _clean_isin(isin)
            if len(cleaned) >= 10:
                isin_map[cleaned] = code
    return isin_map


def fetch_text_url(url: str, timeout: int = 15) -> str:
    """Fetch UTF-8 text from an HTTP(S) endpoint using stdlib urllib."""
    req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def resolve_yahoo_ticker(symbol: str, equity_overrides: dict[str, str]) -> str:
    """Map an Indian broker equity/ETF symbol to a Yahoo Finance ticker."""
    sym = str(symbol).strip().upper()
    if sym in equity_overrides:
        return equity_overrides[sym].strip().upper()
    if sym.endswith((".NS", ".BO")):
        return sym
    if sym.endswith("-X"):
        return f"{sym[:-2]}.BO"
    if sym.endswith("-E"):
        return f"{sym[:-2]}.NS"
    return f"{sym}.NS"


def _compute_dma_entry(valid_closes: list[float]) -> dict[str, float] | None:
    if len(valid_closes) < 50:
        return None
    window = valid_closes[-200:]
    sma_200 = sum(window) / len(window)
    last_close = valid_closes[-1]
    high_52w = max(valid_closes[-252:])
    if sma_200 <= 0:
        return None
    out = {
        "sma_200": round(sma_200, 2),
        "pct_vs_200dma": round((last_close - sma_200) / sma_200 * 100.0, 2),
        "days_count": len(valid_closes),
    }
    if high_52w > 0:
        out["high_52w"] = round(high_52w, 2)
        out["pct_from_52w_high"] = round((last_close - high_52w) / high_52w * 100.0, 2)
    return out


def _fetch_yahoo_single_with_dma(
    ticker: str, timeout: int = 12
) -> tuple[tuple[float, str] | None, dict[str, float] | None]:
    encoded = urllib.parse.quote(ticker, safe=".")
    url = YAHOO_CHART_URL.format(ticker=encoded)
    raw = fetch_text_url(url, timeout=timeout)
    payload = json.loads(raw)
    results = payload.get("chart", {}).get("result") or []
    if not results:
        return None, None
    res = results[0]
    meta = res.get("meta") or {}
    timestamps = res.get("timestamp") or []
    closes = ((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []

    valid_pairs = [
        (ts, float(c)) for ts, c in zip(timestamps, closes) if c is not None and float(c) > 0
    ]
    if valid_pairs:
        last_ts, last_close = valid_pairs[-1]
        dt_str = datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d")
        dma_entry = _compute_dma_entry([c for _, c in valid_pairs])
        return (last_close, dt_str), dma_entry

    reg_price = meta.get("regularMarketPrice")
    if reg_price is not None and float(reg_price) > 0:
        return (float(reg_price), datetime.now().strftime("%Y-%m-%d")), None
    return None, None


def _fetch_yahoo_single_urllib(ticker: str, timeout: int = 12) -> tuple[float, str] | None:
    quote, _ = _fetch_yahoo_single_with_dma(ticker, timeout=timeout)
    return quote


def fetch_yahoo_prices_and_dma(
    tickers: list[str],
    timeout: int = 15,
    single_fetcher: Callable[[str, int], tuple[float, str] | None] | None = None,
) -> tuple[dict[str, tuple[float, str]], dict[str, dict[str, float]]]:
    """Fetch latest closes and 200-DMA metrics using 1y Yahoo data."""
    unique_tickers = sorted({t for t in tickers if t})
    if not unique_tickers:
        return {}, {}

    prices: dict[str, tuple[float, str]] = {}
    dmas: dict[str, dict[str, float]] = {}

    try:
        import yfinance as yf  # type: ignore

        df = yf.download(
            tickers=unique_tickers,
            period="1y",
            progress=False,
            threads=True,
            auto_adjust=False,
            group_by="ticker",
        )
        if isinstance(df, pd.DataFrame) and not df.empty:
            if isinstance(df.columns, pd.MultiIndex):
                for ticker in unique_tickers:
                    if ticker in df.columns.get_level_values(0):
                        series = df[ticker].get("Close")
                    elif ticker in df.columns.get_level_values(1):
                        series = df.xs(ticker, level=1, axis=1).get("Close")
                    else:
                        continue
                    if series is not None:
                        valid = series.dropna()
                        valid_vals = [float(v) for v in valid.tolist() if float(v) > 0]
                        if valid_vals:
                            prices[ticker] = (
                                valid_vals[-1],
                                pd.Timestamp(valid.index[-1]).strftime("%Y-%m-%d"),
                            )
                            dma_entry = _compute_dma_entry(valid_vals)
                            if dma_entry:
                                dmas[ticker] = dma_entry
            elif len(unique_tickers) == 1 and "Close" in df.columns:
                valid = df["Close"].dropna()
                valid_vals = [float(v) for v in valid.tolist() if float(v) > 0]
                if valid_vals:
                    prices[unique_tickers[0]] = (
                        valid_vals[-1],
                        pd.Timestamp(valid.index[-1]).strftime("%Y-%m-%d"),
                    )
                    dma_entry = _compute_dma_entry(valid_vals)
                    if dma_entry:
                        dmas[unique_tickers[0]] = dma_entry
    except Exception:
        pass

    missing = [t for t in unique_tickers if t not in prices]
    for ticker in missing:
        try:
            if single_fetcher is not None:
                quote = single_fetcher(ticker, timeout)
                if quote is not None:
                    prices[ticker] = quote
            else:
                quote, dma_entry = _fetch_yahoo_single_with_dma(ticker, timeout=timeout)
                if quote is not None:
                    prices[ticker] = quote
                if dma_entry:
                    dmas[ticker] = dma_entry
        except Exception:
            continue

    return prices, dmas


def fetch_yahoo_prices(
    tickers: list[str],
    timeout: int = 15,
    single_fetcher: Callable[[str, int], tuple[float, str] | None] | None = None,
) -> dict[str, tuple[float, str]]:
    """Fetch latest closing prices for Yahoo Finance tickers via yfinance with urllib fallback."""
    prices, _ = fetch_yahoo_prices_and_dma(
        tickers, timeout=timeout, single_fetcher=single_fetcher
    )
    return prices


def _load_json_safe(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_price_cache(cache_path: str, payload: dict) -> None:
    if not cache_path:
        return
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def refresh_holdings_prices(
    holdings: pd.DataFrame,
    symbol_map: dict | None = None,
    cache_path: str | None = "data/cache/latest_prices.json",
    amfi_fetcher: Callable[[str], str] | None = None,
    yahoo_fetcher: Callable[[list[str]], dict[str, tuple[float, str]]] | None = None,
    use_cache_only: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """Refresh holdings current_price, current_value, and unrealized_pnl from AMFI & Yahoo."""
    if holdings.empty:
        return holdings.copy(), {
            "updated_mf": 0,
            "total_mf": 0,
            "updated_eq": 0,
            "total_eq": 0,
            "unmatched": [],
            "errors": [],
        }

    df = holdings.copy()
    df["price_source"] = "export"
    df["price_as_of"] = None

    smap = symbol_map or {}
    eq_overrides = {str(k).upper(): str(v).upper() for k, v in smap.get("equity_overrides", {}).items()}
    mf_codes_map = {str(k).upper(): str(v).strip() for k, v in smap.get("mf_scheme_codes", {}).items()}

    mf_mask = df.apply(is_mutual_fund_row, axis=1)
    eq_mask = ~mf_mask

    errors: list[str] = []
    by_isin: dict[str, tuple[float, str]] = {}
    by_code: dict[str, tuple[float, str]] = {}
    by_name: dict[str, tuple[float, str]] = {}
    isin_to_code: dict[str, str] = {}

    if mf_mask.any() and not use_cache_only:
        try:
            raw_amfi = (amfi_fetcher or fetch_text_url)(AMFI_NAV_URL)
            by_isin, by_code, by_name = parse_amfi_nav_all(raw_amfi)
            isin_to_code = parse_amfi_isin_to_code(raw_amfi)
        except Exception as exc:
            errors.append(f"AMFI fetch failed: {exc}")

    yahoo_prices: dict[str, tuple[float, str]] = {}
    yahoo_dmas: dict[str, dict[str, float]] = {}
    if eq_mask.any() and not use_cache_only:
        eq_tickers = [
            resolve_yahoo_ticker(sym, eq_overrides)
            for sym in df.loc[eq_mask, "symbol"].tolist()
        ]
        try:
            if yahoo_fetcher is not None:
                yahoo_prices = yahoo_fetcher(eq_tickers)
            else:
                yahoo_prices, yahoo_dmas = fetch_yahoo_prices_and_dma(eq_tickers)
        except Exception as exc:
            errors.append(f"Yahoo Finance fetch failed: {exc}")

    # Fall back to cached quotes if live fetch failed or partially missed
    cached = _load_json_safe(cache_path) if cache_path else {}
    cached_mf_isin = {k: tuple(v) for k, v in cached.get("mf_by_isin", {}).items()}
    cached_mf_code = {k: tuple(v) for k, v in cached.get("mf_by_code", {}).items()}
    cached_eq = {k: tuple(v) for k, v in cached.get("equity_by_ticker", {}).items()}
    cached_isin_to_code = dict(cached.get("isin_to_code", {}))
    cached_dma = dict(cached.get("equity_dma_by_ticker", {}))

    updated_mf = 0
    updated_eq = 0
    unmatched: list[str] = []
    used_cache = False

    new_mf_isin: dict[str, list] = dict(cached.get("mf_by_isin", {}))
    new_mf_code: dict[str, list] = dict(cached.get("mf_by_code", {}))
    new_eq: dict[str, list] = dict(cached.get("equity_by_ticker", {}))
    new_isin_to_code: dict[str, str] = dict(cached_isin_to_code)
    new_dma: dict[str, dict[str, float]] = {**cached_dma, **yahoo_dmas}

    for idx, row in df.iterrows():
        qty = float(row["qty"])
        invested = float(row["invested_value"])
        sym_upper = str(row["symbol"]).strip().upper()
        isin = _clean_isin(row.get("isin"))

        quote: tuple[float, str] | None = None
        source = "export"

        if bool(mf_mask.loc[idx]):
            scheme_code = (
                mf_codes_map.get(sym_upper, "")
                or isin_to_code.get(isin, "")
                or cached_isin_to_code.get(isin, "")
            )
            norm_name = _normalize_scheme_name(row["name"])
            if isin and isin in by_isin:
                quote, source = by_isin[isin], "live:amfi"
            elif scheme_code and scheme_code in by_code:
                quote, source = by_code[scheme_code], "live:amfi"
            elif norm_name in by_name:
                quote, source = by_name[norm_name], "live:amfi"
            elif isin and isin in cached_mf_isin:
                quote, source = cached_mf_isin[isin], "cache:amfi"
                used_cache = True
            elif scheme_code and scheme_code in cached_mf_code:
                quote, source = cached_mf_code[scheme_code], "cache:amfi"
                used_cache = True

            if quote is not None:
                updated_mf += 1
                if source.startswith("live"):
                    if isin:
                        new_mf_isin[isin] = [quote[0], quote[1]]
                        if isin in isin_to_code:
                            new_isin_to_code[isin] = isin_to_code[isin]
                    if scheme_code:
                        new_mf_code[scheme_code] = [quote[0], quote[1]]
            else:
                unmatched.append(f"MF:{row['name']}")
        else:
            ticker = resolve_yahoo_ticker(sym_upper, eq_overrides)
            if ticker in yahoo_prices:
                quote, source = yahoo_prices[ticker], "live:yahoo"
                new_eq[ticker] = [quote[0], quote[1]]
            elif ticker in cached_eq:
                quote, source = cached_eq[ticker], "cache:yahoo"
                used_cache = True

            if quote is not None:
                updated_eq += 1
            else:
                unmatched.append(f"EQ:{row['symbol']} ({ticker})")

        if quote is not None and quote[0] > 0:
            price, as_of = float(quote[0]), str(quote[1])
            new_val = qty * price
            df.at[idx, "current_price"] = price
            df.at[idx, "current_value"] = new_val
            df.at[idx, "unrealized_pnl"] = new_val - invested
            df.at[idx, "price_as_of"] = as_of
            df.at[idx, "price_source"] = source

    if cache_path and (by_isin or by_code or yahoo_prices):
        _save_price_cache(
            cache_path,
            {
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "mf_by_isin": new_mf_isin,
                "mf_by_code": new_mf_code,
                "isin_to_code": new_isin_to_code,
                "equity_by_ticker": new_eq,
                "equity_dma_by_ticker": new_dma,
            },
        )

    return df, {
        "updated_mf": updated_mf,
        "total_mf": int(mf_mask.sum()),
        "updated_eq": updated_eq,
        "total_eq": int(eq_mask.sum()),
        "unmatched": unmatched,
        "errors": errors,
        "used_cache": used_cache,
        "isin_to_code": new_isin_to_code,
        "dma_by_ticker": new_dma,
    }


def load_cached_price_metadata(cache_path: str) -> tuple[dict[str, str], dict[str, dict[str, float]]]:
    """Return cached ISIN->AMFI code map and equity 200-DMA metrics."""
    cached = _load_json_safe(cache_path)
    return dict(cached.get("isin_to_code", {})), dict(cached.get("equity_dma_by_ticker", {}))
