from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
import json
import math
import os
import statistics
import urllib.parse
import urllib.request
from typing import Callable

import pandas as pd

from src.ingest.market_data import is_mutual_fund_row

MFAPI_URL = "https://api.mfapi.in/mf/{scheme_code}"
MFAPI_SEARCH_URL = "https://api.mfapi.in/mf/search?q={query}"
BENCHMARK_NIFTY50_CODE = "120716"  # UTI Nifty 50 Index Fund - Direct Plan - Growth
RISK_FREE_ANNUAL = 0.065
DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0 (portfolio-advisor/1.0)"}

_PASSIVE_KW = ("INDEX", "NIFTY", "SENSEX", "ETF", "BEES", "FOF", "PASSIVE", "EQUAL WEIGHT", "MOMENTUM", "LOW VOL")
_THEMATIC_KW = ("PSU", "INNOVATION", "INFRA", "PHARMA", "HEALTHCARE", "BANK", "FINTECH", "IT ", "TECH", "ENERGY", "AUTO", "CONSUMPTION", "MANUFACTURING", "DEFENCE")
_LARGE_CAP_KW = ("LARGE CAP", "LARGECAP", "BLUECHIP", "TOP 100", "NIFTY 50", "NIFTY 100", "SENSEX")
_GOLD_SILVER_KW = ("GOLD", "SILVER")


def is_passive_mf(name: str) -> bool:
    u = str(name or "").upper()
    return any(k in u for k in _PASSIVE_KW)


def classify_mf_passive_profile(
    name: str,
    plan_type: str = "",
    asset_class: str = "",
    alpha_3y: float | None = None,
) -> dict:
    """Classify a mutual fund into Core/Satellite layers & recommend Direct Passive switches."""
    u = str(name or "").upper()
    ac = str(asset_class or "")
    is_reg = str(plan_type or "").lower() == "regular"
    passive = is_passive_mf(u)
    is_gold = ac == "Gold & Silver" or any(k in u for k in _GOLD_SILVER_KW)
    is_thematic = (not is_gold) and (not passive) and any(k in u for k in _THEMATIC_KW)
    is_large = (not is_gold) and ("MID" not in u and "SMALL" not in u) and any(k in u for k in _LARGE_CAP_KW)

    if is_gold:
        layer = "Precious Metals (Passive ETF/FoF)"
        target = (
            "Switch to GOLDBEES / SILVERBEES ETF (or Direct FoF) — avoid Regular + FoF fee double-layering"
            if is_reg else "Keep (check Gold/Silver ETF spread vs iNAV)"
        )
    elif ac == "Debt MF" or any(k in u for k in ("LIQUID", "MONEY MARKET", "CORPORATE BOND", "ARBITRAGE", "GILT", "SHORT TERM", "OVER NIGHT")):
        layer = "Fixed Income / Debt"
        target = "Switch to Direct Plan if exit slab/tax allows (or hold Arbitrage/Corp Bond)" if is_reg else "Keep Direct Debt Core"
    elif passive:
        layer = "Core Passive Index" if any(k in u for k in ("NIFTY 50", "NIFTY 100", "NIFTY 500", "SENSEX", "NEXT 50")) else "Satellite Factor / Smart Beta"
        target = "Switch to Direct Index Plan (same index, zero trail)" if is_reg else "Keep Low-TER Direct Index Core"
    elif is_thematic:
        layer = "Satellite Thematic / Sectoral"
        target = (
            "Treat as <10% Satellite; exit on strength or switch to Direct Core Nifty 500 Index"
            if is_reg else "Cap Satellite <= 10%; monitor cycle timing"
        )
    elif is_large:
        layer = "Active Large-Cap"
        if is_reg:
            target = "Switch to Nifty 50 / Nifty 100 Direct Index Fund (cut trail + active fee drag)"
        elif alpha_3y is not None and alpha_3y < 0:
            target = "Negative 3Y alpha vs Nifty 50 — shift fresh SIPs to Direct Nifty 50/500 Index"
        else:
            target = "Hold Direct; compare future SIPs vs Nifty 50 Index"
    elif "HYBRID" in u or ac == "Hybrid MF":
        layer = "Hybrid Allocation"
        target = "Switch to Direct Aggressive Hybrid / Flexi+Debt Mix" if is_reg else "Hold Direct (check 65/35 rebalance)"
    else:
        layer = "Active Core / Mid-Small-Flexi"
        target = "Switch to Same Scheme Direct Growth (keep active alpha in Flexi/Mid/Small)" if is_reg else "Hold Direct (Varsity active sweet spot)"

    return {
        "is_passive": passive,
        "is_gold": is_gold,
        "is_thematic": is_thematic,
        "is_large_cap": is_large,
        "strategy_layer": layer,
        "switch_target": target,
    }


def _fetch_json_url(url: str, timeout: int = 15) -> dict | list:
    req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def parse_mfapi_history(payload: dict) -> list[tuple[date, float]]:
    """Parse mfapi.in JSON payload into ascending (date, nav) pairs."""
    points: list[tuple[date, float]] = []
    for row in payload.get("data") or []:
        dt_str = str(row.get("date") or "").strip()
        nav_str = str(row.get("nav") or "").strip()
        if not dt_str or not nav_str:
            continue
        try:
            dt = datetime.strptime(dt_str, "%d-%m-%Y").date()
            nav = float(nav_str)
        except ValueError:
            continue
        if nav > 0:
            points.append((dt, nav))
    points.sort(key=lambda x: x[0])
    return points


def _compute_rolling_cagrs(points: list[tuple[date, float]], years: int) -> list[float]:
    if len(points) < 2:
        return []
    dates = [p[0] for p in points]
    min_start = dates[0]
    target_days = round(years * 365.25)
    cagrs: list[float] = []

    for dt, nav in points:
        lookback = dt - timedelta(days=target_days)
        if lookback < min_start - timedelta(days=7):
            continue
        idx = bisect_left(dates, lookback)
        best_idx = None
        best_diff = 999
        for cand in (idx - 1, idx, idx + 1):
            if 0 <= cand < len(dates):
                diff = abs((dates[cand] - lookback).days)
                if diff <= 7 and diff < best_diff:
                    best_diff = diff
                    best_idx = cand
        if best_idx is None:
            continue
        old_dt, old_nav = points[best_idx]
        elapsed_days = (dt - old_dt).days
        if old_nav <= 0 or elapsed_days < years * 350:
            continue
        cagr = ((nav / old_nav) ** (365.25 / elapsed_days) - 1.0) * 100.0
        cagrs.append(cagr)
    return cagrs


def _monthly_return_map(
    points: list[tuple[date, float]], months_back: int = 36
) -> tuple[dict[tuple[int, int], float], float | None]:
    """Return {(year, month): monthly_ret} and geometric annualized return over up to `months_back` months."""
    if len(points) < 30:
        return {}, None

    month_end: dict[tuple[int, int], tuple[date, float]] = {}
    for dt, nav in points:
        key = (dt.year, dt.month)
        if key not in month_end or dt > month_end[key][0]:
            month_end[key] = (dt, nav)

    ordered = sorted(month_end.items(), key=lambda x: x[0])
    if len(ordered) < 13:
        return {}, None

    # Keep last (months_back + 1) month-end observations to yield up to `months_back` returns
    recent = ordered[-(months_back + 1) :]
    rets: dict[tuple[int, int], float] = {}
    for i in range(1, len(recent)):
        key, (_, cur_nav) = recent[i]
        _, (_, prev_nav) = recent[i - 1]
        if prev_nav > 0:
            rets[key] = (cur_nav / prev_nav) - 1.0

    if len(rets) < 12:
        return rets, None

    start_dt, start_nav = recent[0][1]
    end_dt, end_nav = recent[-1][1]
    yrs = (end_dt - start_dt).days / 365.25
    ann_ret = ((end_nav / start_nav) ** (1.0 / yrs) - 1.0) if (yrs > 0 and start_nav > 0) else None
    return rets, ann_ret


def compute_mf_varsity_metrics(
    points: list[tuple[date, float]],
    asset_class: str = "Equity MF",
    bench_points: list[tuple[date, float]] | None = None,
) -> dict:
    """Compute Varsity Module 11 metrics: 3Y/5Y rolling CAGR, SD, Sharpe, Sortino, and Capture."""
    if len(points) < 30:
        return {"verdict": "INSUFFICIENT HISTORY", "summary": "Less than 1 month of NAV history"}

    r3 = _compute_rolling_cagrs(points, 3)
    r5 = _compute_rolling_cagrs(points, 5)
    roll_3y_med = round(statistics.median(r3), 2) if r3 else None
    roll_3y_min = round(min(r3), 2) if r3 else None
    roll_5y_med = round(statistics.median(r5), 2) if r5 else None

    m_rets, ann_ret = _monthly_return_map(points, months_back=36)
    std_dev_pct = None
    sharpe = None
    sortino = None

    if len(m_rets) >= 12 and ann_ret is not None:
        vals = list(m_rets.values())
        m_std = statistics.stdev(vals)
        ann_std = m_std * math.sqrt(12)
        std_dev_pct = round(ann_std * 100.0, 2)
        if ann_std > 0:
            sharpe = round((ann_ret - RISK_FREE_ANNUAL) / ann_std, 2)

        rf_m = (1.0 + RISK_FREE_ANNUAL) ** (1.0 / 12.0) - 1.0
        downside_sq = [min(0.0, r - rf_m) ** 2 for r in vals]
        down_dev = math.sqrt(sum(downside_sq) / len(vals)) * math.sqrt(12)
        if down_dev > 0:
            sortino = round((ann_ret - RISK_FREE_ANNUAL) / down_dev, 2)

    up_capture = None
    down_capture = None
    alpha_3y = None
    tracking_diff_pct = None
    tracking_error_pct = None
    is_equity_like = asset_class in ("Equity MF", "Hybrid MF")

    if is_equity_like and bench_points:
        b_r3 = _compute_rolling_cagrs(bench_points, 3)
        if roll_3y_med is not None and b_r3:
            alpha_3y = round(roll_3y_med - statistics.median(b_r3), 2)

        b_rets, b_ann_ret = _monthly_return_map(bench_points, months_back=36)
        if ann_ret is not None and b_ann_ret is not None:
            tracking_diff_pct = round((ann_ret - b_ann_ret) * 100.0, 2)

        # Daily tracking error (annualized SD of daily fund return - benchmark return)
        f_by_day = {dt: nav for dt, nav in points}
        b_by_day = {dt: nav for dt, nav in bench_points}
        common_days = sorted(set(f_by_day.keys()) & set(b_by_day.keys()))
        if len(common_days) >= 60:
            recent_days = common_days[-253:]
            daily_diffs: list[float] = []
            for i in range(1, len(recent_days)):
                d0, d1 = recent_days[i - 1], recent_days[i]
                if f_by_day[d0] > 0 and b_by_day[d0] > 0:
                    fr = (f_by_day[d1] / f_by_day[d0]) - 1.0
                    br = (b_by_day[d1] / b_by_day[d0]) - 1.0
                    daily_diffs.append(fr - br)
            if len(daily_diffs) >= 30:
                tracking_error_pct = round(statistics.stdev(daily_diffs) * math.sqrt(252) * 100.0, 2)

        common_keys = sorted(set(m_rets.keys()) & set(b_rets.keys()))
        if len(common_keys) >= 12:
            up_f = [m_rets[k] for k in common_keys if b_rets[k] > 0]
            up_b = [b_rets[k] for k in common_keys if b_rets[k] > 0]
            dn_f = [m_rets[k] for k in common_keys if b_rets[k] < 0]
            dn_b = [b_rets[k] for k in common_keys if b_rets[k] < 0]
            if up_b and sum(up_b) > 0:
                up_capture = round(sum(up_f) / sum(up_b) * 100.0, 1)
            if dn_b and sum(dn_b) < 0:
                down_capture = round(sum(dn_f) / sum(dn_b) * 100.0, 1)

    # Varsity evaluation verdict
    if is_equity_like:
        if (
            (roll_3y_med is not None and roll_3y_med < 10.0 and alpha_3y is not None and alpha_3y < -2.0)
            or (sharpe is not None and sharpe < 0.40 and down_capture is not None and down_capture > 105.0)
        ):
            verdict = "UNDERPERFORMER / REVIEW"
        elif (
            ((sharpe is not None and sharpe >= 0.70) or (sortino is not None and sortino >= 1.0))
            and (
                (alpha_3y is not None and alpha_3y >= 0.0)
                or (down_capture is not None and down_capture <= 95.0)
                or (alpha_3y is None)
            )
        ):
            verdict = "OUTPERFORMER / KEEP"
        else:
            verdict = "IN-LINE / HOLD"
    else:
        if (roll_3y_med is not None and roll_3y_med < 5.0) and (sharpe is None or sharpe < 0.0):
            verdict = "LAGGARD / REVIEW"
        elif (sharpe is not None and sharpe >= 0.50) or (roll_3y_med is not None and roll_3y_med >= 6.5):
            verdict = "STEADY / KEEP"
        else:
            verdict = "IN-LINE / HOLD"

    return {
        "latest_nav_date": points[-1][0].isoformat(),
        "history_years": round((points[-1][0] - points[0][0]).days / 365.25, 1),
        "roll_3y_med": roll_3y_med,
        "roll_3y_min": roll_3y_min,
        "roll_5y_med": roll_5y_med,
        "std_dev_pct": std_dev_pct,
        "sharpe": sharpe,
        "sortino": sortino,
        "up_capture": up_capture,
        "down_capture": down_capture,
        "alpha_3y": alpha_3y,
        "tracking_diff_pct": tracking_diff_pct,
        "tracking_error_pct": tracking_error_pct,
        "verdict": verdict,
    }


def fetch_nse_etf_liquidity(
    symbol: str,
    quote_fetcher: Callable[[str], dict] | None = None,
) -> dict:
    """Fetch live ETF LTP, iNAV, premium/discount %, and order-book bid-ask spread % from NSE."""
    sym = str(symbol or "").strip().upper()
    if not sym:
        return {}
    if quote_fetcher is not None:
        data = quote_fetcher(sym) or {}
    else:
        from src.ingest.fundamentals import NseSession

        sess = NseSession()
        base = json.loads(sess.get_text(f"https://www.nseindia.com/api/quote-equity?symbol={urllib.parse.quote(sym)}"))
        trade = json.loads(
            sess.get_text(f"https://www.nseindia.com/api/quote-equity?symbol={urllib.parse.quote(sym)}&section=trade_info")
        )
        data = {"quote": base, "trade": trade}

    quote = data.get("quote") or data
    trade = data.get("trade") or {}
    price_info = quote.get("priceInfo") or {}
    ltp = price_info.get("lastPrice")
    inav = price_info.get("iNavValue")
    try:
        ltp_f = float(ltp) if ltp not in (None, "", "NA") else None
    except (TypeError, ValueError):
        ltp_f = None
    try:
        inav_f = float(inav) if inav not in (None, "", "NA") else None
    except (TypeError, ValueError):
        inav_f = None

    prem_pct = round((ltp_f - inav_f) / inav_f * 100.0, 2) if (ltp_f and inav_f and inav_f > 0) else None

    spread_pct = None
    ob = trade.get("marketDeptOrderBook") or quote.get("marketDeptOrderBook") or {}
    bids = ob.get("bid") or []
    asks = ob.get("ask") or []
    try:
        best_bid = float((bids[0] or {}).get("price") or 0) if bids else 0.0
        best_ask = float((asks[0] or {}).get("price") or 0) if asks else 0.0
        if best_bid > 0 and best_ask >= best_bid:
            mid = (best_bid + best_ask) / 2.0
            spread_pct = round((best_ask - best_bid) / mid * 100.0, 3)
    except (TypeError, ValueError, KeyError, IndexError):
        spread_pct = None

    if (spread_pct is not None and spread_pct > 0.50) or (prem_pct is not None and abs(prem_pct) > 1.50):
        status = "WIDE SPREAD / iNAV PREMIUM — USE LIMIT ORDER"
    elif ltp_f:
        status = "LIQUID / FAIR (Place Limit Near iNAV)"
    else:
        status = "VERIFY iNAV ON NSE BEFORE ORDER"

    return {
        "symbol": sym,
        "ltp": ltp_f,
        "inav": inav_f,
        "premium_pct": prem_pct,
        "spread_pct": spread_pct,
        "status": status,
    }


def fetch_nse_etf_bulk_map(raw_json_text: str | None = None) -> dict[str, dict]:
    """Fetch live NSE `/api/etf` table covering LTP, NAV, iNAV premium %, turnover (Cr), and 30d/1Y returns."""
    if raw_json_text is None:
        from src.ingest.fundamentals import NseSession

        sess = NseSession()
        raw_json_text = sess.get_text("https://www.nseindia.com/api/etf")
    payload = json.loads(raw_json_text or "{}")
    rows = payload.get("data") or []
    out: dict[str, dict] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        sym = str(r.get("symbol") or "").strip().upper()
        if not sym:
            continue
        try:
            ltp_f = float(r.get("ltP") or 0) or None
        except (TypeError, ValueError):
            ltp_f = None
        try:
            nav_f = float(r.get("nav") or 0) or None
        except (TypeError, ValueError):
            nav_f = None
        prem_pct = round((ltp_f - nav_f) / nav_f * 100.0, 2) if (ltp_f and nav_f and nav_f > 0) else None
        try:
            trd_raw = r.get("trdVal") or (r.get("meta") or {}).get("trdVal") or 0
            turnover_cr = round(float(trd_raw) / 1e7, 2)
        except (TypeError, ValueError):
            turnover_cr = None
        try:
            chg_30d = round(float(r.get("perChange30d")), 2) if r.get("perChange30d") not in (None, "", "-") else None
        except (TypeError, ValueError):
            chg_30d = None
        try:
            chg_365d = round(float(r.get("perChange365d")), 2) if r.get("perChange365d") not in (None, "", "-") else None
        except (TypeError, ValueError):
            chg_365d = None

        if prem_pct is not None and abs(prem_pct) > 1.5:
            status = f"RICH iNAV PREMIUM ({prem_pct:+.1f}%) — AVOID / LIMIT"
        elif turnover_cr is not None and turnover_cr < 1.5:
            status = f"THIN TURNOVER (Rs. {turnover_cr:.1f}Cr) — PREFER DIRECT INDEX MF"
        elif ltp_f:
            status = "LIQUID / FAIR (Place Limit Near iNAV)"
        else:
            status = "VERIFY iNAV ON NSE BEFORE ORDER"

        out[sym] = {
            "symbol": sym,
            "ltp": ltp_f,
            "inav": nav_f,
            "premium_pct": prem_pct,
            "spread_pct": abs(prem_pct) if prem_pct is not None else None,
            "turnover_cr": turnover_cr,
            "per_change_30d": chg_30d,
            "per_change_365d": chg_365d,
            "asset": str(r.get("assets") or "").strip(),
            "status": status,
        }
    return out


def load_mf_analytics_cache(cache_path: str) -> dict[str, dict]:
    if not cache_path or not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f) or {}
        return data.get("schemes", {})
    except Exception:
        return {}


def save_mf_analytics_cache(cache_path: str, schemes_data: dict[str, dict]) -> None:
    if not cache_path:
        return
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(
            {"fetched_at": datetime.now().isoformat(timespec="seconds"), "schemes": schemes_data},
            f,
            indent=2,
        )


def _resolve_scheme_code(
    row: pd.Series,
    mf_codes_map: dict[str, str],
    isin_to_code: dict[str, str],
    json_fetcher: Callable[[str], dict | list] | None = None,
) -> str:
    sym_upper = str(row.get("symbol", "")).strip().upper()
    if sym_upper in mf_codes_map:
        return mf_codes_map[sym_upper]
    isin = str(row.get("isin") or "").strip().upper()
    if isin and isin in isin_to_code:
        return isin_to_code[isin]
    if json_fetcher is not None or sym_upper:
        try:
            q = urllib.parse.quote(str(row.get("name", sym_upper)))
            res = (json_fetcher or _fetch_json_url)(MFAPI_SEARCH_URL.format(query=q))
            if isinstance(res, list) and res and res[0].get("schemeCode"):
                return str(res[0]["schemeCode"])
        except Exception:
            pass
    return ""


def refresh_mf_analytics(
    holdings: pd.DataFrame,
    symbol_map: dict | None = None,
    isin_to_code: dict[str, str] | None = None,
    cache_path: str = "data/cache/mf_analytics.json",
    max_workers: int = 4,
    json_fetcher: Callable[[str], dict | list] | None = None,
) -> tuple[dict[str, dict], dict]:
    """Fetch mfapi.in histories for portfolio MFs and compute Varsity rolling/risk metrics."""
    cached = load_mf_analytics_cache(cache_path)
    if holdings.empty:
        return cached, {"fetched": 0, "total": 0}

    mf_rows = holdings[holdings.apply(is_mutual_fund_row, axis=1)]
    if mf_rows.empty:
        return cached, {"fetched": 0, "total": 0}

    smap = symbol_map or {}
    mf_codes_map = {str(k).upper(): str(v).strip() for k, v in smap.get("mf_scheme_codes", {}).items()}
    isin_map = {str(k).upper(): str(v).strip() for k, v in (isin_to_code or {}).items()}
    fetcher = json_fetcher or _fetch_json_url

    # Fetch benchmark (UTI Nifty 50 Direct Growth) once
    bench_points: list[tuple[date, float]] | None = None
    try:
        bench_payload = fetcher(MFAPI_URL.format(scheme_code=BENCHMARK_NIFTY50_CODE))
        if isinstance(bench_payload, dict):
            bench_points = parse_mfapi_history(bench_payload)
    except Exception:
        bench_points = None

    targets: list[tuple[str, str, str]] = []
    for _, r in mf_rows.iterrows():
        key = str(r["name"]).strip().upper()
        code = _resolve_scheme_code(r, mf_codes_map, isin_map, json_fetcher=fetcher)
        if code:
            targets.append((key, code, str(r["asset_class"])))

    updated = dict(cached)
    fetched_count = 0

    def _run_one(item: tuple[str, str, str]) -> tuple[str, dict]:
        name_key, code, asset_cls = item
        payload = fetcher(MFAPI_URL.format(scheme_code=code))
        if not isinstance(payload, dict):
            return name_key, {}
        pts = parse_mfapi_history(payload)
        metrics = compute_mf_varsity_metrics(pts, asset_class=asset_cls, bench_points=bench_points)
        metrics["scheme_code"] = code
        return name_key, metrics

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_one, t) for t in targets]
        for fut in as_completed(futures):
            try:
                name_key, metrics = fut.result()
                if metrics:
                    updated[name_key] = metrics
                    fetched_count += 1
            except Exception:
                continue

    if updated:
        save_mf_analytics_cache(cache_path, updated)

    return updated, {"fetched": fetched_count, "total": len(mf_rows)}
