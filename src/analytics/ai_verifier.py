"""Pre-Exit [1.3.D] AI Verification powered by local Ollama tool-calling + live Screener/NSE data."""

from datetime import datetime
import json
import os
import re
import urllib.parse
from typing import Callable

import requests

from src.ingest.fundamentals import NseSession, _is_financial_sector
from src.ingest.sector_filings import fetch_sector_kpis_for_symbol

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_CACHE_PATH = "data/cache/pre_exit_verifications.json"
DEFAULT_DECISION_HISTORY_PATH = "data/cache/decision_history.json"
PREFERRED_MODELS = ("qwen3:latest", "llama3.2:latest", "qwen3.8:latest", "deepseek-r1:latest")


def _strip_tags(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", str(raw or "")).replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", txt).strip()


def parse_screener_quarters_html(html_text: str, last_n: int = 6) -> dict:
    """Parse Screener `<section id="quarters">` into structured recent quarterly financials."""
    if not html_text:
        return {}
    m = re.search(r'<section\s+id="quarters"[^>]*>(.*?)</section>', html_text, re.S | re.I)
    if not m:
        return {}
    sec = m.group(1)
    rows_html = re.findall(r"<tr[^>]*>(.*?)</tr>", sec, re.S | re.I)
    if not rows_html:
        return {}

    headers = [_strip_tags(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", rows_html[0], re.S | re.I)]
    period_cols = headers[1:]
    if not period_cols:
        return {}
    periods = period_cols[-last_n:]

    metrics: dict[str, list[str]] = {}
    target_labels = (
        "sales",
        "yoy sales growth",
        "operating profit",
        "opm %",
        "profit before tax",
        "net profit",
        "eps in rs",
    )
    for row_h in rows_html[1:]:
        cells = [_strip_tags(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_h, re.S | re.I)]
        if len(cells) < 2:
            continue
        label = re.sub(r"\s*\+$", "", cells[0]).strip()
        if any(k in label.lower() for k in target_labels):
            vals = cells[1:][-last_n:]
            metrics[label] = vals

    rows_by_period: list[dict[str, str]] = [{"period": p} for p in periods]
    for label, vals in metrics.items():
        offset = len(periods) - len(vals)
        for i, val in enumerate(vals):
            idx = offset + i
            if 0 <= idx < len(rows_by_period):
                rows_by_period[idx][label] = val

    return {"periods": periods, "metrics": metrics, "quarters_by_period": rows_by_period}


def fetch_screener_quarterly_results(symbol: str, session: requests.Session | None = None) -> dict:
    """Fetch Screener consolidated (or standalone fallback) quarterly table for `symbol`."""
    sym = str(symbol).strip().upper()
    sess = session or requests.Session()
    headers = {"User-Agent": "Mozilla/5.0 (compatible; portfolio-advisor/1.0)"}
    for suffix in ("consolidated/", ""):
        url = f"https://www.screener.in/company/{urllib.parse.quote(sym)}/{suffix}"
        try:
            resp = sess.get(url, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
            parsed = parse_screener_quarters_html(resp.text)
            if parsed.get("metrics"):
                parsed["url"] = url
                parsed["symbol"] = sym
                return parsed
        except Exception:
            continue
    return {"symbol": sym, "periods": [], "metrics": {}, "error": "Quarterly results unavailable on Screener."}


def fetch_nse_announcements(symbol: str, limit: int = 8, session: NseSession | None = None) -> list[dict]:
    """Fetch recent NSE corporate announcements for `symbol`."""
    sym = str(symbol).strip().upper()
    sess = session or NseSession()
    url = f"https://www.nseindia.com/api/corporate-announcements?index=equities&symbol={urllib.parse.quote(sym)}"
    try:
        raw = sess.get_text(url)
        data = json.loads(raw)
        if not isinstance(data, list):
            return []
        out = []
        for item in data[:limit]:
            out.append({
                "date": str(item.get("an_dt", "")),
                "subject": str(item.get("desc", "")),
                "summary": str(item.get("attchmntText", ""))[:260],
            })
        return out
    except Exception as exc:
        return [{"error": f"NSE announcements unavailable: {exc}"}]


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_stock_context",
            "description": "Get cached NSE valuation, FII/DII flows, Screener 5Y/10Y ROCE/ROE/FCF ratios, and user's portfolio holding & tax bucket.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string", "description": "NSE equity symbol"}},
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_screener_quarterly_results",
            "description": "Fetch the last 6 quarters of Sales, YoY Sales growth, Operating Profit, OPM %, PBT, Net Profit, and EPS from Screener.in.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string", "description": "NSE equity symbol"}},
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_nse_corporate_announcements",
            "description": "Fetch the latest corporate announcements and board/KMP filings from NSE India.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string", "description": "NSE equity symbol"}},
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sector_filing_kpis",
            "description": "Extract sector-specific KPIs (Bank GNPA/NNPA/NIM/CASA, Infra Order Book) from Screener quarters and NSE filing PDFs.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string", "description": "NSE equity symbol"}},
                "required": ["symbol"],
            },
        },
    },
]


def compute_verification_freshness(
    as_of_str: str | None,
    ref_now: datetime | None = None,
    stale_days: float = 7.0,
) -> dict:
    """Compute human age and >7-day staleness flag for a cached Pre-Exit AI response."""
    raw = str(as_of_str or "").strip()
    if not raw:
        return {"verified_at": "", "age_days": None, "age_label": "Unknown date", "is_stale": True}
    now = ref_now or datetime.now()
    dt = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw, fmt)
            break
        except ValueError:
            continue
    if dt is None:
        return {"verified_at": raw, "age_days": None, "age_label": raw, "is_stale": True}

    age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
    if age_days < 1.0:
        hrs = int(age_days * 24)
        age_label = "Just now" if hrs == 0 else f"{hrs}h ago"
    else:
        age_label = f"{int(age_days)}d ago"
    return {
        "verified_at": raw,
        "age_days": round(age_days, 2),
        "age_label": age_label,
        "is_stale": age_days > stale_days,
    }


def enrich_verifications_with_freshness(
    cache: dict[str, dict],
    ref_now: datetime | None = None,
    stale_days: float = 7.0,
) -> dict[str, dict]:
    """Attach `age_days`, `age_label`, and `is_stale` (>7d) metadata to cached AI results."""
    out: dict[str, dict] = {}
    for sym, entry in (cache or {}).items():
        if not isinstance(entry, dict):
            continue
        fresh = compute_verification_freshness(entry.get("as_of"), ref_now=ref_now, stale_days=stale_days)
        out[sym] = {**entry, **fresh}
    return out


def extract_ai_verdict_gist(entry: dict | None) -> dict | None:
    """Extract normalized call (`SELL`/`TRIM`/`HOLD`), classification, and 1-line summary from AI audit."""
    if not entry or not isinstance(entry, dict):
        return None
    ans = str(entry.get("answer") or "").strip()
    if not ans:
        return None

    dec_match = re.search(r"Final Decision\s*\*?\*?\s*:\s*\*?\*?\s*(.+)", ans, re.I)
    dec_line = dec_match.group(1).strip() if dec_match else ans.splitlines()[-1].strip()
    lead = re.split(r"[(\n]", dec_line, maxsplit=1)[0].strip(" .*`:-").upper()

    if "TRIM" in lead or "REDUCE" in lead:
        call = "TRIM"
    elif "SELL" in lead or "EXIT" in lead:
        call = "SELL"
    elif "HOLD" in lead:
        call = "HOLD"
    else:
        call = "REVIEW"

    cls_match = re.search(r"Classification\s*\*?\*?\s*:\s*\*?\*?\s*([^(.\n]+)", ans, re.I)
    cls_label = cls_match.group(1).strip(" .*`:-") if cls_match else ""
    cls_short = cls_label.title() if cls_label else ""

    reason_m = re.search(r"\(([^)]+)\)", dec_line)
    reason = reason_m.group(1).strip() if reason_m else ""
    if len(reason) > 115:
        reason = reason[:112].rstrip() + "..."

    summary_parts = [p for p in (cls_short, reason) if p]
    return {
        "call": call,
        "decision_label": lead or call,
        "classification": cls_short,
        "summary": " — ".join(summary_parts) if summary_parts else (lead or call),
        "as_of": str(entry.get("as_of") or ""),
        "age_label": str(entry.get("age_label") or ""),
        "is_stale": bool(entry.get("is_stale")),
    }


def _num_val(val: object) -> float | None:
    if val is None or val == "":
        return None
    try:
        v = float(val)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


def evaluate_pre_exit_quantitatively(
    symbol: str,
    fund: dict | None,
    ai_entry: dict | None = None,
    holding_ctx: dict | None = None,
    sector_kpis: dict | None = None,
) -> dict:
    """Compute a coverage-normalized 0-100 Quantitative IPS scorecard with 3 axes (Quality/Trajectory/Valuation)."""
    f = fund or {}
    h = holding_ctx or {}
    sk = sector_kpis or {}
    ai_gist = extract_ai_verdict_gist(ai_entry)
    ans_upper = str((ai_entry or {}).get("answer") or "").upper()
    is_fin = _is_financial_sector(f.get("industry"))

    earned = 0
    avail = 0
    q_earned = 0
    q_avail = 0
    pillars: list[str] = []

    # Pillar 1: Capital Efficiency (0-25 when available)
    roe = _num_val(f.get("roe"))
    roce = _num_val(f.get("roce"))
    p1_pct = None
    if is_fin and roe is not None:
        p1 = 25 if roe >= 13.0 else (16 if roe >= 10.0 else (9 if roe >= 8.0 else 0))
        earned += p1
        avail += 25
        q_earned += p1
        q_avail += 25
        p1_pct = round(p1 / 25 * 100)
        pillars.append(f"ROE {roe:.1f}%: {p1}/25")
    elif roce is not None:
        p1 = 25 if roce >= 15.0 else (16 if roce >= 12.0 else (8 if roce >= 8.0 else 0))
        earned += p1
        avail += 25
        q_earned += p1
        q_avail += 25
        p1_pct = round(p1 / 25 * 100)
        pillars.append(f"ROCE {roce:.1f}%: {p1}/25")
    else:
        pillars.append("Capital Eff: N/A (excluded)")

    # Pillar 2: Earnings & Profitability (0-25 when available)
    eps_neg = bool(f.get("eps_negative"))
    p_ttm = _num_val(f.get("profit_ttm"))
    p_5y = _num_val(f.get("profit_5y"))
    pe_raw = _num_val(f.get("pe"))
    pe = pe_raw if (pe_raw is not None and pe_raw > 0) else None
    if pe_raw is not None and pe_raw <= 0:
        eps_neg = True
    if eps_neg or p_ttm is not None or p_5y is not None or pe is not None:
        avail += 25
        q_avail += 25
        if eps_neg or (p_ttm is not None and p_ttm < 0):
            p2 = 0
            p2_lbl = f"Loss/NegEPS ({p_ttm:+.0f}% TTM): 0/25" if p_ttm is not None else "Loss/NegEPS: 0/25"
        elif (p_ttm is not None and p_ttm >= 15.0) or (p_5y is not None and p_5y >= 12.0):
            p2 = 25
            best_p = p_ttm if p_ttm is not None else p_5y
            p2_lbl = f"Profit {best_p:+.0f}%: 25/25"
        else:
            p2 = 15
            p2_lbl = f"Profit {p_ttm:+.0f}%: 15/25" if p_ttm is not None else "Positive EPS: 15/25"
        earned += p2
        q_earned += p2
        pillars.append(p2_lbl)
    else:
        pillars.append("Profit: N/A (excluded)")

    # Pillar 3: Revenue Growth (0-10) & Cash Flow Quality (0-10)
    s_ttm = _num_val(f.get("sales_ttm"))
    s_5y = _num_val(f.get("sales_5y"))
    s_best = s_ttm if s_ttm is not None else s_5y
    p3_parts: list[str] = []
    p3_got = 0
    p3_max = 0
    if s_best is not None:
        s_pts = 10 if s_best >= 12.0 else (6 if s_best >= 5.0 else 0)
        p3_got += s_pts
        p3_max += 10
        p3_parts.append(f"Sales {s_best:+.0f}%")
    fcf = _num_val(f.get("fcf"))
    cfo_neg5 = int(f.get("cfo_neg5") or 0)
    if is_fin:
        if roe is not None:
            f_pts = 10 if roe >= 10.0 else 5
            p3_got += f_pts
            p3_max += 10
            p3_parts.append("Fin Sector")
    elif fcf is not None:
        f_pts = 10 if fcf > 0 else (4 if cfo_neg5 < 2 else 0)
        p3_got += f_pts
        p3_max += 10
        p3_parts.append(f"FCF {fcf:+.0f}Cr")
    if p3_max > 0:
        earned += p3_got
        avail += p3_max
        q_earned += p3_got
        q_avail += p3_max
        pillars.append(f"{' & '.join(p3_parts)}: {p3_got}/{p3_max}")
    else:
        pillars.append("Sales & FCF: N/A (excluded)")

    # Pillar 4: Institutional Flows (0-8) & 200-DMA Trend (0-7)
    fii_q = _num_val(f.get("fii_qoq_pp"))
    dii_q = _num_val(f.get("dii_qoq_pp"))
    inst_q = (fii_q or 0.0) + (dii_q or 0.0) if (fii_q is not None or dii_q is not None) else None
    dma = _num_val(f.get("pct_vs_200dma"))
    p4_parts: list[str] = []
    p4_got = 0
    p4_max = 0
    if inst_q is not None:
        f_pts = 8 if inst_q >= 0.2 else (4 if inst_q > -0.5 else 0)
        p4_got += f_pts
        p4_max += 8
        p4_parts.append(f"Inst {inst_q:+.2f}pp")
    if dma is not None:
        d_pts = 7 if dma >= 0.0 else (3 if dma >= -10.0 else 0)
        p4_got += d_pts
        p4_max += 7
        p4_parts.append(f"200DMA {dma:+.1f}%")
    if p4_max > 0:
        earned += p4_got
        avail += p4_max
        pillars.append(f"{', '.join(p4_parts)}: {p4_got}/{p4_max}")
    else:
        pillars.append("Flows & 200DMA: N/A (excluded)")

    # Pillar 5: Sector-Aware Valuation (P/B for Financials, P/E for Non-Financials)
    sec_pe = _num_val(f.get("sector_pe"))
    dd = _num_val(f.get("pct_from_52w_high"))
    pb = _num_val(f.get("pb"))
    if pb is None:
        lp = _num_val(f.get("last_price"))
        bv = _num_val(f.get("book_value"))
        if lp is not None and bv is not None and bv > 0:
            pb = round(lp / bv, 2)
    peak_rich = (pe is not None and pe > 65.0 and (dd is None or dd > -10.0)) and not is_fin

    val_max = 0
    val_pts = 0
    if is_fin and pb is not None:
        val_max = 15
        if pb <= 1.8:
            val_pts = 15
            valuation_label = f"Attractive P/B {pb:.2f}x"
        elif pb <= 3.0:
            val_pts = 11
            valuation_label = f"Fair P/B {pb:.2f}x"
        elif pb <= 4.5:
            val_pts = 6
            valuation_label = f"Elevated P/B {pb:.2f}x"
        else:
            val_pts = 2
            valuation_label = f"Rich P/B {pb:.2f}x"
    elif peak_rich:
        val_max = 15
        val_pts = 2
        valuation_label = f"Peak P/E {pe:.1f} (Trim)"
    elif pe is not None and sec_pe is not None and pe <= sec_pe * 1.25:
        val_max = 15
        val_pts = 15
        valuation_label = f"Fair P/E {pe:.1f}<=Sec {sec_pe:.1f}"
    elif pe is not None:
        val_max = 15
        val_pts = 10
        valuation_label = f"P/E {pe:.1f}"
    elif eps_neg:
        valuation_label = "NegEPS (Loss-making)"
    else:
        valuation_label = "Valuation N/A"

    if val_max > 0:
        earned += val_pts
        avail += val_max
        pillars.append(f"{valuation_label}: {val_pts}/{val_max}")
    else:
        pillars.append(f"{valuation_label} (excluded)")

    coverage_pct = int(round(avail))  # total possible weights sum to 100
    quality_score = int(round(q_earned / q_avail * 100)) if q_avail > 0 else None

    ai_cls = (ai_gist or {}).get("classification", "").upper()
    ai_call = (ai_gist or {}).get("call", "")
    ai_perm_det = "PERMANENT DETERIORATION" in ai_cls or "PERMANENT DETERIORATION" in ans_upper
    ai_temp_cycle = "TEMPORARY" in ai_cls
    ai_gov_flag = any(k in ans_upper for k in ("RESIGNATION", "SEBI", "FRAUD", "DEFAULT", "CLARIFICATION SOUGHT"))

    base_score = int(round(earned / avail * 100)) if avail > 0 else 0
    ai_penalty = 0
    if ai_call == "SELL":
        ai_penalty -= 8
    if ai_perm_det:
        ai_penalty -= 5
    if ai_gov_flag and (quality_score is None or quality_score < 60):
        ai_penalty -= 4

    sector_kpi_badges: list[str] = []
    gnpa = _num_val(sk.get("gnpa_pct"))
    nnpa = _num_val(sk.get("nnpa_pct"))
    nim = _num_val(sk.get("nim_pct"))
    casa = _num_val(sk.get("casa_pct"))
    order_book = _num_val(sk.get("order_book_cr"))
    if gnpa is not None:
        sector_kpi_badges.append(f"GNPA {gnpa:.2f}%")
        if is_fin:
            if gnpa <= 2.0:
                ai_penalty += 4
            elif gnpa > 5.0:
                ai_penalty -= 6
    if nnpa is not None:
        sector_kpi_badges.append(f"NNPA {nnpa:.2f}%")
    if nim is not None:
        sector_kpi_badges.append(f"NIM {nim:.2f}%")
    if casa is not None:
        sector_kpi_badges.append(f"CASA {casa:.1f}%")
    if order_book is not None:
        sector_kpi_badges.append(f"Order Book Rs. {order_book:,.0f}Cr")
    for b in sector_kpi_badges:
        pillars.append(b)

    total_score = max(0, min(100, base_score + ai_penalty)) if avail > 0 else 0
    if ai_penalty < 0 and avail > 0:
        pillars.append(f"Risk/KPI Adj: {ai_penalty}")

    # Axis 2: Trajectory Classification
    if coverage_pct < 55:
        trajectory = "INSUFFICIENT DATA"
    elif ai_perm_det or (eps_neg and (p1_pct is None or p1_pct < 40)) or (
        s_best is not None and s_best < 0 and p_ttm is not None and p_ttm < 0
    ):
        trajectory = "STRUCTURAL DETERIORATION"
    elif ai_temp_cycle or (dma is not None and dma < 0 and (quality_score or 0) >= 55):
        trajectory = "CYCLICAL WEAKNESS"
    else:
        trajectory = "IMPROVING / STABLE"

    val_rs = float(h.get("val") or 0.0)
    pnl_rs = float(h.get("pnl") or 0.0)
    qty = int(round(float(h.get("qty") or 0)))

    # Hard Gate: Missing/low data coverage (<55%) never turns into an automatic SELL
    if coverage_pct < 55:
        final_call = "VERIFY / INSUFFICIENT DATA"
        action_kind = "VERIFY"
    elif peak_rich and total_score >= 45 and val_rs >= 25000 and pnl_rs > 15000:
        final_call = "PART-TRIM 25%"
        action_kind = "TRIM"
    elif total_score < 40:
        if val_rs >= 25000 and ai_call == "HOLD" and ai_temp_cycle:
            final_call = "REVIEW CONFLICT"
            action_kind = "TRIM"
        else:
            final_call = "EXECUTE SELL"
            action_kind = "SELL"
    elif total_score < 55 or (eps_neg and (quality_score is None or quality_score < 60)):
        if val_rs >= 25000 and ai_call == "HOLD" and ai_temp_cycle:
            final_call = "REVIEW CONFLICT"
            action_kind = "TRIM"
        else:
            final_call = "TRIM 50% / VERIFY"
            action_kind = "TRIM"
    else:
        final_call = "HOLD"
        action_kind = "HOLD"

    rec_qty = 0
    if action_kind == "SELL" and qty > 0:
        rec_qty = qty
    elif action_kind == "TRIM" and qty > 0:
        pct = 0.25 if "25%" in final_call else 0.50
        rec_qty = max(1, (qty * int(pct * 100) + 99) // 100)

    if coverage_pct < 55:
        consistency = (
            f"Data coverage is {coverage_pct}% (<55% gate) — missing financials excluded, never scored 0. "
            f"Verify filings manually before trading."
        )
        consistency_kind = "INSUFFICIENT_DATA"
    elif not ai_gist:
        consistency = f"AI pending — Quantitative IPS score {total_score}/100 (Coverage {coverage_pct}%)."
        consistency_kind = "PENDING"
    elif final_call == "REVIEW CONFLICT":
        consistency = (
            f"Core Conflict Gate (>= Rs. 25k): Quant {total_score}/100 weak vs AI 'Temporary Cycle HOLD'. "
            f"Human review required before selling."
        )
        consistency_kind = "CORE_CONFLICT"
    elif ai_perm_det and ai_call == "HOLD" and action_kind in ("SELL", "TRIM"):
        consistency = (
            f"AI Contradiction Resolved: AI wrote 'Permanent Deterioration' then hedged 'HOLD'; "
            f"Quant {total_score}/100 (Coverage {coverage_pct}%) confirms {final_call}."
        )
        consistency_kind = "HEDGED_RESOLVED"
    elif ai_call == "HOLD" and action_kind in ("SELL", "TRIM"):
        consistency = (
            f"Quant Overrides AI Hedge: Score {total_score}/100 (Quality {quality_score if quality_score is not None else 'N/A'}/100) → {final_call}."
        )
        consistency_kind = "QUANT_OVERRIDE"
    elif ai_perm_det and action_kind == "HOLD":
        consistency = (
            f"Quant Overrides Conservative AI: Strong Quality {quality_score if quality_score is not None else 'N/A'}/100 ({total_score}/100) → HOLD core."
        )
        consistency_kind = "QUANT_OVERRIDE_HOLD"
    elif (ai_call == "SELL" and action_kind == "SELL") or (ai_call == action_kind):
        consistency = f"AI & Quant Aligned ({total_score}/100 · Coverage {coverage_pct}%) → {final_call}."
        consistency_kind = "ALIGNED"
    else:
        consistency = f"Combined Evaluation ({total_score}/100 · Coverage {coverage_pct}%) → {final_call}."
        consistency_kind = "ALIGNED"

    return {
        "symbol": str(symbol).upper(),
        "score": total_score,
        "coverage_pct": coverage_pct,
        "quality_score": quality_score,
        "trajectory": trajectory,
        "valuation_label": valuation_label,
        "final_call": final_call,
        "action_kind": action_kind,
        "rec_qty": rec_qty,
        "consistency": consistency,
        "consistency_kind": consistency_kind,
        "pillars": pillars,
        "sector_kpi_badges": sector_kpi_badges,
        "ai_call": ai_call or None,
        "ai_cls": (ai_gist or {}).get("classification") or None,
    }


def load_decision_history(history_path: str = DEFAULT_DECISION_HISTORY_PATH) -> list[dict]:
    if not history_path or not os.path.exists(history_path):
        return []
    try:
        with open(history_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def latest_decisions_by_symbol(history: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for entry in history or []:
        sym = str(entry.get("symbol") or "").strip().upper()
        if sym:
            latest[sym] = entry
    return latest


def record_decision_action(
    history_path: str,
    symbol: str,
    decision: str,
    call: str = "",
    score: int | None = None,
    coverage_pct: int | None = None,
    price: float = 0.0,
    qty: int = 0,
    tax_bucket: str = "",
    note: str = "",
) -> dict:
    """Append an explicit human approval / execution / deferral record to local decision history."""
    sym = str(symbol or "").strip().upper()
    dec = str(decision or "").strip().upper()
    if not sym:
        raise ValueError("Missing symbol.")
    if dec not in ("APPROVED", "EXECUTED", "DEFERRED"):
        raise ValueError("Decision must be APPROVED, EXECUTED, or DEFERRED.")
    entry = {
        "symbol": sym,
        "decision": dec,
        "call": str(call or ""),
        "score": score,
        "coverage_pct": coverage_pct,
        "price": round(float(price or 0.0), 2),
        "qty": int(qty or 0),
        "tax_bucket": str(tax_bucket or ""),
        "note": str(note or "").strip(),
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    hist = load_decision_history(history_path)
    hist.append(entry)
    os.makedirs(os.path.dirname(history_path) or ".", exist_ok=True)
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=2)
    return entry


def load_verification_cache(cache_path: str = DEFAULT_CACHE_PATH) -> dict[str, dict]:
    if not cache_path or not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def save_verification_cache(cache_path: str, data: dict[str, dict]) -> None:
    if not cache_path:
        return
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def pick_ollama_model(ollama_url: str = DEFAULT_OLLAMA_URL, requested_model: str | None = None) -> str:
    """Discover an installed tool-capable Ollama model from `/api/tags`."""
    if requested_model:
        return requested_model
    resp = requests.get(f"{ollama_url.rstrip('/')}/api/tags", timeout=5)
    resp.raise_for_status()
    models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
    for cand in PREFERRED_MODELS:
        if cand in models:
            return cand
    for name in models:
        if "embed" not in name.lower():
            return name
    raise RuntimeError("No non-embedding Ollama models found at " + ollama_url)


def run_ollama_pre_exit_verify(
    symbol: str,
    prompt: str,
    stock_context: dict,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    model: str | None = None,
    cache_path: str | None = DEFAULT_CACHE_PATH,
    force: bool = False,
    quarters_fetcher: Callable[[str], dict] | None = None,
    announcements_fetcher: Callable[[str], list[dict]] | None = None,
    chat_poster: Callable[[str, dict], dict] | None = None,
) -> dict:
    """Execute IPS [1.3.D] Pre-Exit AI verification via Ollama with Screener/NSE tool calls."""
    sym = str(symbol).strip().upper()
    if not force and cache_path:
        cached = load_verification_cache(cache_path)
        if sym in cached:
            fresh = compute_verification_freshness(cached[sym].get("as_of"))
            return {**cached[sym], **fresh, "cached": True}

    chosen_model = model or pick_ollama_model(ollama_url=ollama_url)
    nse_sess = None if (quarters_fetcher and announcements_fetcher) else NseSession()

    def _run_tool(name: str, args: dict) -> str:
        t_sym = str((args or {}).get("symbol") or sym).strip().upper()
        if name == "get_stock_context":
            return json.dumps(stock_context, default=str)
        if name == "get_screener_quarterly_results":
            data = (
                quarters_fetcher(t_sym)
                if quarters_fetcher is not None
                else fetch_screener_quarterly_results(t_sym)
            )
            compact = {
                "symbol": data.get("symbol", t_sym),
                "quarters_by_period": data.get("quarters_by_period", []),
                "error": data.get("error"),
            }
            return json.dumps(compact, default=str)
        if name == "get_nse_corporate_announcements":
            data = (
                announcements_fetcher(t_sym)
                if announcements_fetcher is not None
                else fetch_nse_announcements(t_sym, limit=6, session=nse_sess)
            )
            return json.dumps(data, default=str)
        if name == "get_sector_filing_kpis":
            ind = str((stock_context.get("fundamentals") or {}).get("industry") or "")
            data = fetch_sector_kpis_for_symbol(
                t_sym,
                industry=ind,
                session=nse_sess,
                ann_fetcher=announcements_fetcher,
            )
            return json.dumps(data, default=str)
        return json.dumps({"error": f"Unknown tool: {name}"})

    def _post_chat(payload: dict) -> dict:
        if chat_poster is not None:
            return chat_poster(f"{ollama_url.rstrip('/')}/api/chat", payload)
        r = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=120)
        r.raise_for_status()
        return r.json()

    messages: list[dict] = [
        {
            "role": "system",
            "content": (
                "You are a disciplined Indian equity analyst performing an IPS [1.3.D] Pre-Exit sanity check. "
                "ALWAYS call `get_stock_context`, `get_screener_quarterly_results`, and `get_nse_corporate_announcements` "
                "before answering. Read numbers strictly from `quarters_by_period` (each dict pairs exact quarter with exact metric). "
                "Never invent or guess a number not returned by the tools. Reply concisely in 5 short bullets: "
                "(1) Classification: TEMPORARY CYCLE vs. PERMANENT DETERIORATION vs. PEAK VALUATION TRIM, "
                "(2) Exact Quarterly Trend (cite exact reporting periods & latest announcement dates from tool output), "
                "(3) Disconfirming / Bull-vs-Bear Evidence & Governance Signal (list any counter-evidence and NSE filing dates), "
                "(4) What Would Invalidate This Call + 2 exact quarterly KPIs to verify before placing any sell order, "
                "(5) Final Decision: pick ONE consistent action — EXECUTE SELL if Classification is PERMANENT DETERIORATION (never say HOLD & MONITOR when deteriorating), "
                "PART-TRIM if PEAK VALUATION TRIM, or HOLD & MONITOR only if TEMPORARY CYCLE with strong ROCE/ROE."
            ),
        },
        {
            "role": "user",
            "content": f"Symbol: {sym}\nAction context: {stock_context.get('action_summary', '')}\nQuestion: {prompt}",
        },
    ]

    tools_used: list[str] = []
    final_text = ""

    for _ in range(5):
        payload = {
            "model": chosen_model,
            "messages": messages,
            "tools": TOOL_DEFINITIONS,
            "stream": False,
            "think": False,
            "options": {"num_ctx": 8192, "temperature": 0.1},
        }
        resp = _post_chat(payload)
        msg = resp.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        if tool_calls:
            messages.append(msg)
            for tc in tool_calls:
                fn = (tc.get("function") or {})
                fn_name = str(fn.get("name", ""))
                fn_args = fn.get("arguments") or {}
                if isinstance(fn_args, str):
                    try:
                        fn_args = json.loads(fn_args)
                    except Exception:
                        fn_args = {}
                tools_used.append(fn_name)
                result_str = _run_tool(fn_name, fn_args)
                messages.append({
                    "role": "tool",
                    "name": fn_name,
                    "content": result_str,
                })
            continue

        final_text = str(msg.get("content") or "").strip()
        break

    if not final_text:
        raise RuntimeError(f"Ollama model '{chosen_model}' did not return a final answer for {sym}.")

    as_of_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    fresh = compute_verification_freshness(as_of_str)
    entry = {
        "ok": True,
        "symbol": sym,
        "engine": f"ollama:{chosen_model}",
        "tools_used": list(dict.fromkeys(tools_used)),
        "answer": final_text,
        "as_of": as_of_str,
        **fresh,
        "cached": False,
    }
    if cache_path:
        cache = load_verification_cache(cache_path)
        cache[sym] = entry
        save_verification_cache(cache_path, cache)
    return entry
