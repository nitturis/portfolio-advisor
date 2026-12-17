"""Pre-Exit [1.3.D] AI Verification powered by local Ollama tool-calling + live Screener/NSE data."""

from datetime import datetime
import json
import os
import re
import urllib.parse
from typing import Callable

import requests

from src.ingest.fundamentals import NseSession, _is_financial_sector

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_CACHE_PATH = "data/cache/pre_exit_verifications.json"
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
) -> dict:
    """Compute a deterministic 0-100 Quantitative IPS [1.3.D] scorecard resolving mixed/hedged AI answers."""
    f = fund or {}
    h = holding_ctx or {}
    ai_gist = extract_ai_verdict_gist(ai_entry)
    ans_upper = str((ai_entry or {}).get("answer") or "").upper()
    is_fin = _is_financial_sector(f.get("industry"))

    # Pillar 1: Capital Efficiency (0-25)
    roe = _num_val(f.get("roe"))
    roce = _num_val(f.get("roce"))
    if is_fin and roe is not None:
        p1 = 25 if roe >= 13.0 else (16 if roe >= 10.0 else (9 if roe >= 8.0 else 0))
        p1_lbl = f"ROE {roe:.1f}%: {p1}/25"
    elif roce is not None:
        p1 = 25 if roce >= 15.0 else (16 if roce >= 12.0 else (8 if roce >= 8.0 else 0))
        p1_lbl = f"ROCE {roce:.1f}%: {p1}/25"
    else:
        p1 = 8
        p1_lbl = "ROCE N/A: 8/25"

    # Pillar 2: Earnings & Profitability (0-25)
    eps_neg = bool(f.get("eps_negative"))
    p_ttm = _num_val(f.get("profit_ttm"))
    p_5y = _num_val(f.get("profit_5y"))
    pe = _num_val(f.get("pe"))
    if eps_neg or (p_ttm is not None and p_ttm < 0):
        p2 = 0
        p2_lbl = f"Loss/NegEPS ({p_ttm:+.0f}% TTM): 0/25" if p_ttm is not None else "Loss/NegEPS: 0/25"
    elif (p_ttm is not None and p_ttm >= 15.0) or (p_5y is not None and p_5y >= 12.0):
        p2 = 25
        best_p = p_ttm if p_ttm is not None else p_5y
        p2_lbl = f"Profit {best_p:+.0f}%: 25/25"
    elif p_ttm is not None or p_5y is not None or pe is not None:
        p2 = 15
        p2_lbl = f"Profit {p_ttm:+.0f}%: 15/25" if p_ttm is not None else "Positive EPS: 15/25"
    else:
        p2 = 6
        p2_lbl = "Profit N/A: 6/25"

    # Pillar 3: Revenue & Free Cash Flow (0-20)
    s_ttm = _num_val(f.get("sales_ttm"))
    s_5y = _num_val(f.get("sales_5y"))
    s_best = s_ttm if s_ttm is not None else s_5y
    if s_best is not None:
        s_pts = 10 if s_best >= 12.0 else (6 if s_best >= 5.0 else 0)
        s_txt = f"Sales {s_best:+.0f}%"
    else:
        s_pts = 4
        s_txt = "Sales N/A"

    fcf = _num_val(f.get("fcf"))
    cfo_neg5 = int(f.get("cfo_neg5") or 0)
    if is_fin:
        fcf_pts = 10 if (roe is not None and roe >= 10.0) else 5
        fcf_txt = "Fin Sector"
    elif fcf is not None:
        fcf_pts = 10 if fcf > 0 else (4 if cfo_neg5 < 2 else 0)
        fcf_txt = f"FCF {fcf:+.0f}Cr"
    else:
        fcf_pts = 3
        fcf_txt = "FCF N/A"
    p3 = s_pts + fcf_pts
    p3_lbl = f"{s_txt} & {fcf_txt}: {p3}/20"

    # Pillar 4: Institutional Flow & 200-DMA Trend (0-15)
    fii_q = _num_val(f.get("fii_qoq_pp"))
    dii_q = _num_val(f.get("dii_qoq_pp"))
    inst_q = (fii_q or 0.0) + (dii_q or 0.0) if (fii_q is not None or dii_q is not None) else None
    if inst_q is not None:
        flow_pts = 8 if inst_q >= 0.2 else (4 if inst_q > -0.5 else 0)
        flow_txt = f"Inst {inst_q:+.2f}pp"
    else:
        flow_pts = 4
        flow_txt = "Inst N/A"

    dma = _num_val(f.get("pct_vs_200dma"))
    if dma is not None:
        dma_pts = 7 if dma >= 0.0 else (3 if dma >= -10.0 else 0)
        dma_txt = f"200DMA {dma:+.1f}%"
    else:
        dma_pts = 3
        dma_txt = "200DMA N/A"
    p4 = flow_pts + dma_pts
    p4_lbl = f"{flow_txt}, {dma_txt}: {p4}/15"

    # Pillar 5: Valuation & AI Qualitative Audit (0-15 + up to -10 penalty)
    sec_pe = _num_val(f.get("sector_pe"))
    dd = _num_val(f.get("pct_from_52w_high"))
    peak_rich = pe is not None and pe > 65.0 and (dd is None or dd > -10.0)
    if peak_rich:
        val_pts = 2
        val_txt = f"Peak P/E {pe:.1f}"
    elif pe is not None and sec_pe is not None and pe <= sec_pe * 1.25:
        val_pts = 15
        val_txt = f"P/E {pe:.1f}<=Sec"
    elif pe is not None:
        val_pts = 10
        val_txt = f"P/E {pe:.1f}"
    else:
        val_pts = 7
        val_txt = "P/E N/A"

    ai_cls = (ai_gist or {}).get("classification", "").upper()
    ai_call = (ai_gist or {}).get("call", "")
    ai_perm_det = "PERMANENT DETERIORATION" in ai_cls or "PERMANENT DETERIORATION" in ans_upper
    ai_gov_flag = any(k in ans_upper for k in ("RESIGNATION", "SEBI", "FRAUD", "DEFAULT", "CLARIFICATION SOUGHT"))
    ai_penalty = 0
    if ai_call == "SELL":
        ai_penalty -= 8
    if ai_perm_det:
        ai_penalty -= 5
    if ai_gov_flag and p1 + p2 < 35:
        ai_penalty -= 4

    p5 = max(0, val_pts + ai_penalty)
    p5_lbl = f"{val_txt}" + (f" (AI {ai_penalty})" if ai_penalty < 0 else "") + f": {p5}/15"

    total_score = max(0, min(100, p1 + p2 + p3 + p4 + p5))

    val_rs = float(h.get("val") or 0.0)
    pnl_rs = float(h.get("pnl") or 0.0)
    qty = int(round(float(h.get("qty") or 0)))

    if not f and not ai_gist:
        final_call = "SELL / VERIFY" if h.get("action_kind") == "SELL" else "HOLD / VERIFY"
        action_kind = str(h.get("action_kind") or "HOLD")
    elif peak_rich and total_score >= 45 and val_rs >= 25000 and pnl_rs > 15000:
        final_call = "PART-TRIM 25%"
        action_kind = "TRIM"
    elif total_score < 40:
        final_call = "EXECUTE SELL"
        action_kind = "SELL"
    elif total_score < 55 or (eps_neg and p1 < 20):
        final_call = "TRIM 50% / VERIFY"
        action_kind = "TRIM"
    else:
        final_call = "HOLD"
        action_kind = "HOLD"

    # Compute exact suggested share count for actionable evaluation in Tab 4
    rec_qty = 0
    if action_kind == "SELL" and qty > 0:
        rec_qty = qty
    elif action_kind == "TRIM" and qty > 0:
        pct = 0.25 if "25%" in final_call else 0.50
        rec_qty = max(1, (qty * int(pct * 100) + 99) // 100)

    # Diagnose AI vs Quant agreement/contradiction
    if not ai_gist:
        consistency = "AI not run yet — Quantitative IPS score only."
        consistency_kind = "PENDING"
    elif ai_perm_det and ai_call == "HOLD" and action_kind in ("SELL", "TRIM"):
        consistency = (
            f"AI Contradiction Resolved: AI wrote 'Permanent Deterioration' then hedged 'HOLD'; "
            f"Quant Score {total_score}/100 confirms {final_call}."
        )
        consistency_kind = "HEDGED_RESOLVED"
    elif ai_call == "HOLD" and action_kind in ("SELL", "TRIM"):
        consistency = (
            f"Quant Overrides AI Hedge: Score {total_score}/100 fails IPS quality gates → {final_call}."
        )
        consistency_kind = "QUANT_OVERRIDE"
    elif ai_perm_det and action_kind == "HOLD":
        consistency = (
            f"Quant Overrides Conservative AI: Strong core metrics ({total_score}/100) → HOLD core."
        )
        consistency_kind = "QUANT_OVERRIDE_HOLD"
    elif (ai_call == "SELL" and action_kind == "SELL") or (ai_call == action_kind):
        consistency = f"AI & Quant Aligned ({total_score}/100) → {final_call}."
        consistency_kind = "ALIGNED"
    else:
        consistency = f"Combined Evaluation ({total_score}/100) → {final_call}."
        consistency_kind = "ALIGNED"

    return {
        "symbol": str(symbol).upper(),
        "score": total_score,
        "final_call": final_call,
        "action_kind": action_kind,
        "rec_qty": rec_qty,
        "consistency": consistency,
        "consistency_kind": consistency_kind,
        "pillars": [p1_lbl, p2_lbl, p3_lbl, p4_lbl, p5_lbl],
        "ai_call": ai_call or None,
        "ai_cls": (ai_gist or {}).get("classification") or None,
    }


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
                "(2) Exact Quarterly Trend (latest 3-4 quarters Sales, YoY%, OPM%, Net Profit from `quarters_by_period`), "
                "(3) Latest Governance / Filings Signal (from NSE announcements), "
                "(4) Exact 2 quarterly KPIs to verify before placing any sell order, "
                "(5) Final Decision: pick ONE consistent action — EXECUTE SELL if Classification is PERMANENT DETERIORATION (do NOT say HOLD & MONITOR when deteriorating), "
                "PART-TRIM if PEAK VALUATION TRIM, or HOLD & MONITOR only if TEMPORARY CYCLE with ROCE >= 15%."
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
