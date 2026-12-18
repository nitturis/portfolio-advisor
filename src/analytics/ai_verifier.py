"""Pre-Exit [1.3.D] AI Verification powered by multi-LLM tool-calling (Online OpenAI-compat/Gnani + Local Ollama)."""

import copy
from datetime import datetime
import json
import os
import re
import threading
import time
import urllib.parse
from typing import Callable

import requests

_LLM_RATE_LOCK = threading.Lock()
_LLM_LAST_CALL_TS: dict[str, float] = {}

from src.ingest.fundamentals import NseSession, _is_financial_sector
from src.ingest.sector_filings import fetch_sector_kpis_for_symbol

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_CACHE_PATH = "data/cache/pre_exit_verifications.json"
DEFAULT_DECISION_HISTORY_PATH = "data/cache/decision_history.json"
DEFAULT_LLM_CONFIG_PATH = "config/llm_providers.json"
DEFAULT_LLM_SECRETS_DIR = "llm_secrets"
PREFERRED_MODELS = ("qwen3:latest", "llama3.2:latest", "qwen3.8:latest", "deepseek-r1:latest")

DEFAULT_LLM_PROVIDERS: list[dict] = [
    {
        "id": "gnani",
        "label": "Gnani Vachana AI (Online)",
        "kind": "openai_compat",
        "endpoint": "https://api.vachana.ai/v1/chat/completions",
        "model": "evon-v3.5",
        "auth_header": "X-API-Key-ID",
        "auth_prefix": "",
        "secret_file": "gnani",
        "env_var": "GNANI_API_KEY",
        "extra_body": {"reasoning_effort": "none"},
        "enabled": True,
    },
    {
        "id": "openai",
        "label": "OpenAI (Online)",
        "kind": "openai_compat",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "secret_file": "openai",
        "env_var": "OPENAI_API_KEY",
        "extra_body": {},
        "enabled": True,
    },
    {
        "id": "openrouter",
        "label": "OpenRouter Multi-Model (Online)",
        "kind": "openai_compat",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "model": "openai/gpt-4o-mini",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "secret_file": "openrouter",
        "env_var": "OPENROUTER_API_KEY",
        "extra_body": {},
        "enabled": True,
    },
    {
        "id": "gemini",
        "label": "Google Gemini (OpenAI Compat)",
        "kind": "openai_compat",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "model": "gemini-2.5-flash",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "secret_file": "gemini",
        "env_var": "GEMINI_API_KEY",
        "extra_body": {},
        "enabled": True,
    },
    {
        "id": "groq",
        "label": "Groq Fast Inference (Online)",
        "kind": "openai_compat",
        "endpoint": "https://api.groq.com/openai/v1/chat/completions",
        "model": "llama-3.3-70b-versatile",
        "auth_header": "Authorization",
        "auth_prefix": "Bearer ",
        "secret_file": "groq",
        "env_var": "GROQ_API_KEY",
        "extra_body": {},
        "enabled": True,
    },
    {
        "id": "ollama",
        "label": "Local Ollama",
        "kind": "ollama",
        "endpoint": DEFAULT_OLLAMA_URL,
        "model": "",
        "auth_header": "",
        "auth_prefix": "",
        "secret_file": "",
        "env_var": "",
        "extra_body": {},
        "enabled": True,
    },
]

_PRE_EXIT_SYSTEM_PROMPT = (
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
)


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


def _safe_secret_path(secrets_dir: str, secret_file: str) -> str | None:
    rel = str(secret_file or "").strip()
    if not rel:
        return None
    base = os.path.abspath(secrets_dir or DEFAULT_LLM_SECRETS_DIR)
    cand = os.path.abspath(os.path.join(base, os.path.basename(rel)))
    if not (cand == base or cand.startswith(base + os.sep)):
        return None
    return cand


def _parse_secret_text(raw: str, preferred_key: str = "") -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if txt.startswith("{"):
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict):
                for k in (preferred_key, "api_key", "key", "token", "secret"):
                    if k and obj.get(k):
                        return str(obj[k]).strip()
                for v in obj.values():
                    if isinstance(v, str) and v.strip():
                        return v.strip()
        except Exception:
            pass
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return ""
    if len(lines) == 1 and "=" not in lines[0]:
        return lines[0].strip().strip('"').strip("'")
    for ln in lines:
        if "=" in ln:
            k, v = ln.split("=", 1)
            k_norm = k.strip().upper().removeprefix("EXPORT ")
            if not preferred_key or k_norm == preferred_key.upper() or k_norm.endswith("API_KEY"):
                return v.strip().strip('"').strip("'")
    return lines[0].strip().strip('"').strip("'")


def resolve_llm_secret(provider: dict, secrets_dir: str = DEFAULT_LLM_SECRETS_DIR) -> str:
    """Resolve an LLM API key from `llm_secrets/<file>` first, then environment variables."""
    env_var = str(provider.get("env_var") or "").strip()
    sfile = str(provider.get("secret_file") or provider.get("id") or "").strip()
    if sfile:
        path = _safe_secret_path(secrets_dir, sfile)
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    val = _parse_secret_text(f.read(), preferred_key=env_var)
                if val:
                    return val
            except OSError:
                pass
    if env_var:
        env_val = str(os.environ.get(env_var) or "").strip()
        if env_val:
            return env_val
    return ""


def _mask_secret(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if len(s) <= 10:
        return "***"
    return f"{s[:5]}...{s[-4:]}"


def save_llm_secret(
    provider_id: str,
    secret_value: str,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
    secret_file: str = "",
) -> str:
    """Persist an API key strictly inside `llm_secrets/` with owner-only `0600` permissions."""
    pid = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(provider_id or "").strip().lower()).strip("_")
    if not pid:
        raise ValueError("Invalid provider id for secret storage.")
    val = str(secret_value or "").strip()
    if not val:
        raise ValueError("Secret value cannot be empty.")
    fname = os.path.basename(str(secret_file or pid).strip()) or pid
    path = _safe_secret_path(secrets_dir, fname)
    if not path:
        raise ValueError("Invalid secret filename.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(val + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return os.path.basename(path)


def _normalize_provider(raw: dict) -> dict:
    pid = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(raw.get("id") or "").strip().lower()).strip("_")
    kind = str(raw.get("kind") or "openai_compat").strip().lower()
    if kind not in ("ollama", "openai_compat"):
        kind = "openai_compat"
    extra = raw.get("extra_body")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra) if extra.strip() else {}
        except Exception:
            extra = {}
    if not isinstance(extra, dict):
        extra = {}
    auth_header = str(raw.get("auth_header") or ("Authorization" if kind == "openai_compat" else "")).strip()
    if "auth_prefix" in raw and raw["auth_prefix"] is not None:
        auth_prefix = str(raw["auth_prefix"])
    else:
        auth_prefix = "Bearer " if auth_header.lower() == "authorization" else ""
    return {
        "id": pid,
        "label": str(raw.get("label") or pid.title()).strip(),
        "kind": kind,
        "endpoint": str(raw.get("endpoint") or (DEFAULT_OLLAMA_URL if kind == "ollama" else "")).strip(),
        "model": str(raw.get("model") or "").strip(),
        "auth_header": auth_header,
        "auth_prefix": auth_prefix,
        "secret_file": os.path.basename(str(raw.get("secret_file") or (pid if kind == "openai_compat" else "")).strip()),
        "env_var": str(raw.get("env_var") or "").strip(),
        "extra_body": extra,
        "enabled": bool(raw.get("enabled", True)),
    }


def load_llm_config(
    config_path: str = DEFAULT_LLM_CONFIG_PATH,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
) -> dict:
    """Load merged built-in + custom LLM providers config (never returning raw API secrets)."""
    by_id: dict[str, dict] = {p["id"]: copy.deepcopy(p) for p in DEFAULT_LLM_PROVIDERS}
    saved_default = ""
    if config_path and os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                saved = json.load(f) or {}
            saved_default = str(saved.get("default_provider") or "").strip().lower()
            for item in saved.get("providers") or []:
                if isinstance(item, dict) and item.get("id"):
                    norm = _normalize_provider(item)
                    if norm["id"]:
                        if norm["id"] in by_id:
                            merged = {**by_id[norm["id"]], **norm}
                            by_id[norm["id"]] = merged
                        else:
                            by_id[norm["id"]] = norm
        except Exception:
            pass

    providers = list(by_id.values())
    if saved_default and saved_default in by_id and by_id[saved_default].get("enabled", True):
        default_provider = saved_default
    else:
        ready_online = next(
            (
                p["id"]
                for p in providers
                if p["kind"] == "openai_compat" and p.get("enabled", True) and resolve_llm_secret(p, secrets_dir)
            ),
            "",
        )
        default_provider = ready_online or "ollama"
    return {"default_provider": default_provider, "providers": providers}


def discover_ollama_models(ollama_url: str = DEFAULT_OLLAMA_URL) -> list[str]:
    resp = requests.get(f"{ollama_url.rstrip('/')}/api/tags", timeout=3)
    resp.raise_for_status()
    return [m.get("name", "") for m in resp.json().get("models", []) if m.get("name") and "embed" not in m.get("name", "").lower()]


def list_llm_providers(
    config_path: str = DEFAULT_LLM_CONFIG_PATH,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
    check_ollama: bool = False,
) -> dict:
    """Return UI-safe LLM provider metadata including secret status hints and readiness."""
    cfg = load_llm_config(config_path=config_path, secrets_dir=secrets_dir)
    out_items: list[dict] = []
    for p in cfg["providers"]:
        item = copy.deepcopy(p)
        if p["kind"] == "ollama":
            models: list[str] = []
            ollama_ok = False
            if check_ollama:
                try:
                    models = discover_ollama_models(p["endpoint"] or DEFAULT_OLLAMA_URL)
                    ollama_ok = bool(models)
                except Exception:
                    models = []
                    ollama_ok = False
            item["has_key"] = True
            item["key_hint"] = "Local (No Key)"
            item["available_models"] = models
            item["ready"] = (ollama_ok if check_ollama else True) and bool(p.get("enabled", True))
        else:
            sec = resolve_llm_secret(p, secrets_dir=secrets_dir)
            item["has_key"] = bool(sec)
            item["key_hint"] = _mask_secret(sec) if sec else ""
            item["available_models"] = [p["model"]] if p.get("model") else []
            item["ready"] = bool(sec and p.get("endpoint") and p.get("model") and p.get("enabled", True))
        out_items.append(item)
    return {"default_provider": cfg["default_provider"], "providers": out_items}


def save_llm_config(
    payload: dict,
    config_path: str = DEFAULT_LLM_CONFIG_PATH,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
) -> dict:
    """Save LLM provider definitions into config JSON and optional API keys into `llm_secrets/`."""
    raw_list = payload.get("providers")
    if not isinstance(raw_list, list) or not raw_list:
        raise ValueError("Providers list cannot be empty.")

    saved_providers: list[dict] = []
    seen_ids: set[str] = set()
    for row in raw_list:
        if not isinstance(row, dict) or not str(row.get("id") or "").strip():
            continue
        norm = _normalize_provider(row)
        if not norm["id"] or norm["id"] in seen_ids:
            continue
        seen_ids.add(norm["id"])
        api_key = str(row.get("api_key") or "").strip()
        if api_key and norm["kind"] == "openai_compat":
            norm["secret_file"] = save_llm_secret(
                norm["id"],
                api_key,
                secrets_dir=secrets_dir,
                secret_file=norm.get("secret_file", ""),
            )
        saved_providers.append(norm)

    if not saved_providers:
        raise ValueError("No valid providers supplied.")

    def_id = str(payload.get("default_provider") or "").strip().lower()
    if def_id not in seen_ids:
        def_id = saved_providers[0]["id"]

    if config_path:
        os.makedirs(os.path.dirname(config_path) or ".", exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump({"default_provider": def_id, "providers": saved_providers}, f, indent=2)
    return list_llm_providers(config_path=config_path, secrets_dir=secrets_dir, check_ollama=False)


def pick_ollama_model(ollama_url: str = DEFAULT_OLLAMA_URL, requested_model: str | None = None) -> str:
    """Discover an installed tool-capable Ollama model from `/api/tags`."""
    if requested_model:
        return requested_model
    models = discover_ollama_models(ollama_url)
    for cand in PREFERRED_MODELS:
        if cand in models:
            return cand
    if models:
        return models[0]
    raise RuntimeError("No non-embedding Ollama models found at " + ollama_url)


def _build_pre_exit_tool_runner(
    symbol: str,
    stock_context: dict,
    quarters_fetcher: Callable[[str], dict] | None = None,
    announcements_fetcher: Callable[[str], list[dict]] | None = None,
) -> Callable[[str, dict], str]:
    sym = str(symbol).strip().upper()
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

    return _run_tool


def _make_verification_entry(
    symbol: str,
    provider: str,
    chosen_model: str,
    tools_used: list[str],
    final_text: str,
    cache_path: str | None = DEFAULT_CACHE_PATH,
) -> dict:
    as_of_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    fresh = compute_verification_freshness(as_of_str)
    entry = {
        "ok": True,
        "symbol": symbol,
        "provider": provider,
        "engine": f"{provider}:{chosen_model}",
        "tools_used": list(dict.fromkeys(tools_used)),
        "answer": final_text,
        "as_of": as_of_str,
        **fresh,
        "cached": False,
    }
    if cache_path:
        cache = load_verification_cache(cache_path)
        cache[symbol] = entry
        save_verification_cache(cache_path, cache)
    return entry


def _extract_http_error_detail(resp: requests.Response) -> str:
    try:
        j = resp.json()
        if isinstance(j, dict):
            err = j.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if j.get("detail"):
                return str(j["detail"])
            if err:
                return str(err)
    except Exception:
        pass
    return (resp.text or resp.reason or f"HTTP {resp.status_code}")[:280]


def _pace_endpoint_request(endpoint: str, min_interval_s: float = 1.15) -> None:
    """Thread-safe per-endpoint rate limiter to respect strict RPS caps (e.g. 1 req/s)."""
    if min_interval_s <= 0:
        return
    key = str(endpoint or "").strip().lower()
    with _LLM_RATE_LOCK:
        now = time.monotonic()
        last = _LLM_LAST_CALL_TS.get(key)
        if last is not None:
            wait_s = min_interval_s - (now - last)
            if wait_s > 0:
                time.sleep(wait_s)
        _LLM_LAST_CALL_TS[key] = time.monotonic()


def _post_json_with_rate_limit(
    endpoint: str,
    headers: dict,
    payload: dict,
    provider_id: str,
    timeout: int = 90,
    min_interval_s: float = 1.15,
) -> dict:
    """Post JSON with per-endpoint pacing and HTTP 429 Retry-After / exponential backoff."""
    backoffs = (1.5, 3.0, 5.0)
    for attempt in range(len(backoffs) + 1):
        _pace_endpoint_request(endpoint, min_interval_s=min_interval_s)
        r = requests.post(endpoint, headers=headers, json=payload, timeout=timeout)
        if r.status_code == 429 and attempt < len(backoffs):
            retry_hdr = r.headers.get("Retry-After")
            try:
                wait_s = max(1.2, float(retry_hdr)) if retry_hdr else backoffs[attempt]
            except ValueError:
                wait_s = backoffs[attempt]
            time.sleep(min(wait_s, 10.0))
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"{provider_id} HTTP {r.status_code}: {_extract_http_error_detail(r)}")
        return r.json()
    raise RuntimeError(f"{provider_id} HTTP 429: Rate limit exceeded after retries.")


def run_openai_compat_pre_exit_verify(
    symbol: str,
    prompt: str,
    stock_context: dict,
    endpoint: str,
    api_key: str,
    model: str,
    provider_id: str = "openai",
    auth_header: str = "Authorization",
    auth_prefix: str = "Bearer ",
    extra_body: dict | None = None,
    cache_path: str | None = DEFAULT_CACHE_PATH,
    force: bool = False,
    quarters_fetcher: Callable[[str], dict] | None = None,
    announcements_fetcher: Callable[[str], list[dict]] | None = None,
    chat_poster: Callable[[str, dict, dict], dict] | None = None,
    prefetch_tools: bool = False,
    min_interval_s: float = 1.15,
) -> dict:
    """Execute IPS [1.3.D] verification via any OpenAI-compatible `/chat/completions` endpoint (Gnani, OpenAI, etc.)."""
    sym = str(symbol).strip().upper()
    if not force and cache_path:
        cached = load_verification_cache(cache_path)
        if sym in cached:
            fresh = compute_verification_freshness(cached[sym].get("as_of"))
            return {**cached[sym], **fresh, "cached": True}

    if not endpoint:
        raise RuntimeError(f"LLM provider '{provider_id}' has no endpoint configured.")
    if not api_key and chat_poster is None:
        raise RuntimeError(f"No API key configured for '{provider_id}'. Add one in Settings -> AI/LLM Providers or llm_secrets/.")
    chosen_model = str(model or "").strip()
    if not chosen_model:
        raise RuntimeError(f"No model configured for '{provider_id}'.")

    run_tool = _build_pre_exit_tool_runner(
        sym,
        stock_context,
        quarters_fetcher=quarters_fetcher,
        announcements_fetcher=announcements_fetcher,
    )
    headers = {"Content-Type": "application/json"}
    if auth_header and api_key:
        headers[auth_header] = f"{auth_prefix}{api_key}"

    def _post_chat(payload: dict) -> dict:
        if chat_poster is not None:
            return chat_poster(endpoint, headers, payload)
        return _post_json_with_rate_limit(
            endpoint,
            headers=headers,
            payload=payload,
            provider_id=provider_id,
            timeout=90,
            min_interval_s=min_interval_s,
        )

    user_content = f"Symbol: {sym}\nAction context: {stock_context.get('action_summary', '')}\nQuestion: {prompt}"
    tools_used: list[str] = []
    use_tools = not prefetch_tools
    if prefetch_tools:
        prefetched = {
            "stock_context": json.loads(run_tool("get_stock_context", {"symbol": sym})),
            "screener_quarters": json.loads(run_tool("get_screener_quarterly_results", {"symbol": sym})),
            "nse_announcements": json.loads(run_tool("get_nse_corporate_announcements", {"symbol": sym})),
        }
        tools_used.extend(["get_stock_context", "get_screener_quarterly_results", "get_nse_corporate_announcements"])
        messages: list[dict] = [
            {"role": "system", "content": _PRE_EXIT_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"{user_content}\n\n"
                    f"Live tool evidence (already fetched — do not invent numbers beyond this):\n"
                    f"{json.dumps(prefetched, default=str)[:10000]}"
                ),
            },
        ]
    else:
        messages = [
            {"role": "system", "content": _PRE_EXIT_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

    final_text = ""
    extra = {k: v for k, v in (extra_body or {}).items() if k not in ("model", "messages", "tools")}

    for turn in range(6):
        payload: dict = {
            "model": chosen_model,
            "messages": messages,
            "temperature": 0.1,
            **extra,
        }
        if use_tools:
            payload["tools"] = TOOL_DEFINITIONS

        try:
            resp = _post_chat(payload)
        except RuntimeError as exc:
            # Automatic fallback if an online endpoint/model does not accept OpenAI `tools`
            if use_tools and turn == 0 and any(w in str(exc).lower() for w in ("tool", "function", "400", "422", "unsupported")):
                use_tools = False
                prefetched = {
                    "stock_context": json.loads(run_tool("get_stock_context", {"symbol": sym})),
                    "screener_quarters": json.loads(run_tool("get_screener_quarterly_results", {"symbol": sym})),
                    "nse_announcements": json.loads(run_tool("get_nse_corporate_announcements", {"symbol": sym})),
                }
                tools_used.extend(["get_stock_context", "get_screener_quarterly_results", "get_nse_corporate_announcements"])
                messages = [
                    {"role": "system", "content": _PRE_EXIT_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            f"{user_content}\n\n"
                            f"Live tool evidence (already fetched):\n{json.dumps(prefetched, default=str)[:9000]}"
                        ),
                    },
                ]
                continue
            raise

        choices = resp.get("choices") or []
        msg = (choices[0].get("message") if choices and isinstance(choices[0], dict) else None) or {}
        tool_calls = msg.get("tool_calls") or []
        if tool_calls and use_tools:
            assistant_msg: dict = {
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            }
            messages.append(assistant_msg)
            for idx, tc in enumerate(tool_calls):
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                fn_args = fn.get("arguments") or {}
                if isinstance(fn_args, str):
                    try:
                        fn_args = json.loads(fn_args)
                    except Exception:
                        fn_args = {}
                tools_used.append(fn_name)
                result_str = run_tool(fn_name, fn_args)
                messages.append({
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or f"call_{turn}_{idx}"),
                    "name": fn_name,
                    "content": result_str,
                })
            continue

        content_val = msg.get("content")
        if isinstance(content_val, list):
            final_text = "".join(
                str(part.get("text") or "") for part in content_val if isinstance(part, dict)
            ).strip()
        else:
            final_text = str(content_val or "").strip()
        break

    if not final_text:
        raise RuntimeError(f"{provider_id} model '{chosen_model}' did not return a final answer for {sym}.")

    return _make_verification_entry(
        sym,
        provider=provider_id,
        chosen_model=chosen_model,
        tools_used=tools_used,
        final_text=final_text,
        cache_path=cache_path,
    )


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
    run_tool = _build_pre_exit_tool_runner(
        sym,
        stock_context,
        quarters_fetcher=quarters_fetcher,
        announcements_fetcher=announcements_fetcher,
    )

    def _post_chat(payload: dict) -> dict:
        if chat_poster is not None:
            return chat_poster(f"{ollama_url.rstrip('/')}/api/chat", payload)
        r = requests.post(f"{ollama_url.rstrip('/')}/api/chat", json=payload, timeout=120)
        r.raise_for_status()
        return r.json()

    messages: list[dict] = [
        {"role": "system", "content": _PRE_EXIT_SYSTEM_PROMPT},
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
                result_str = run_tool(fn_name, fn_args)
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

    return _make_verification_entry(
        sym,
        provider="ollama",
        chosen_model=chosen_model,
        tools_used=tools_used,
        final_text=final_text,
        cache_path=cache_path,
    )


def run_pre_exit_verify(
    symbol: str,
    prompt: str,
    stock_context: dict,
    provider_id: str | None = None,
    model: str | None = None,
    llm_config_path: str = DEFAULT_LLM_CONFIG_PATH,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
    cache_path: str | None = DEFAULT_CACHE_PATH,
    force: bool = False,
    quarters_fetcher: Callable[[str], dict] | None = None,
    announcements_fetcher: Callable[[str], list[dict]] | None = None,
) -> dict:
    """Unified dispatcher routing Pre-Exit [1.3.D] verification to Ollama or any OpenAI-compat LLM."""
    cfg = load_llm_config(config_path=llm_config_path, secrets_dir=secrets_dir)
    chosen_id = str(provider_id or cfg["default_provider"] or "ollama").strip().lower()
    provider = next((p for p in cfg["providers"] if p["id"] == chosen_id), None)
    if provider is None:
        raise ValueError(f"Unknown LLM provider '{chosen_id}'.")

    chosen_model = str(model or "").strip() or str(provider.get("model") or "").strip()
    if provider["kind"] == "ollama":
        return run_ollama_pre_exit_verify(
            symbol=symbol,
            prompt=prompt,
            stock_context=stock_context,
            ollama_url=provider.get("endpoint") or DEFAULT_OLLAMA_URL,
            model=chosen_model or None,
            cache_path=cache_path,
            force=force,
            quarters_fetcher=quarters_fetcher,
            announcements_fetcher=announcements_fetcher,
        )

    api_key = resolve_llm_secret(provider, secrets_dir=secrets_dir)
    return run_openai_compat_pre_exit_verify(
        symbol=symbol,
        prompt=prompt,
        stock_context=stock_context,
        endpoint=provider.get("endpoint") or "",
        api_key=api_key,
        model=chosen_model,
        provider_id=provider["id"],
        auth_header=provider.get("auth_header") or "Authorization",
        auth_prefix=provider.get("auth_prefix", ""),
        extra_body=provider.get("extra_body") or {},
        cache_path=cache_path,
        force=force,
        quarters_fetcher=quarters_fetcher,
        announcements_fetcher=announcements_fetcher,
        prefetch_tools=True,
    )


def test_llm_provider_connection(
    provider_id: str,
    model: str | None = None,
    llm_config_path: str = DEFAULT_LLM_CONFIG_PATH,
    secrets_dir: str = DEFAULT_LLM_SECRETS_DIR,
) -> dict:
    """Run a quick non-destructive latency/connectivity probe on an LLM provider without exposing keys."""
    cfg = load_llm_config(config_path=llm_config_path, secrets_dir=secrets_dir)
    pid = str(provider_id or "").strip().lower()
    provider = next((p for p in cfg["providers"] if p["id"] == pid), None)
    if provider is None:
        raise ValueError(f"Unknown LLM provider '{pid}'.")

    t0 = time.monotonic()
    if provider["kind"] == "ollama":
        url = provider.get("endpoint") or DEFAULT_OLLAMA_URL
        models = discover_ollama_models(url)
        chosen = str(model or "").strip() or (models[0] if models else "")
        return {
            "ok": True,
            "provider": pid,
            "model": chosen or "none",
            "models": models,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "reply": f"{len(models)} model(s) ready on Ollama",
        }

    api_key = resolve_llm_secret(provider, secrets_dir=secrets_dir)
    if not api_key:
        raise RuntimeError(f"No API key found in '{secrets_dir}/' or env '{provider.get('env_var', '')}'.")
    endpoint = provider.get("endpoint") or ""
    chosen = str(model or "").strip() or str(provider.get("model") or "").strip()
    if not endpoint or not chosen:
        raise ValueError("Endpoint and model must be configured before testing.")

    headers = {"Content-Type": "application/json"}
    auth_header = provider.get("auth_header") or "Authorization"
    auth_prefix = provider.get("auth_prefix", "")
    headers[auth_header] = f"{auth_prefix}{api_key}"

    extra = {k: v for k, v in (provider.get("extra_body") or {}).items() if k not in ("model", "messages")}
    payload = {
        "model": chosen,
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 16,
        **extra,
    }
    data = _post_json_with_rate_limit(
        endpoint,
        headers=headers,
        payload=payload,
        provider_id=pid,
        timeout=20,
        min_interval_s=1.15,
    )
    choices = data.get("choices") or []
    msg = (choices[0].get("message") if choices and isinstance(choices[0], dict) else {}) or {}
    reply = str(msg.get("content") or "OK").strip()[:120]
    return {
        "ok": True,
        "provider": pid,
        "model": chosen,
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "reply": reply,
    }
