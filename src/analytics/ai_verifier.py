"""Pre-Exit [1.3.D] AI Verification powered by local Ollama tool-calling + live Screener/NSE data."""

from datetime import datetime
import json
import os
import re
import urllib.parse
from typing import Callable

import requests

from src.ingest.fundamentals import NseSession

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
                "(5) Final Decision: EXECUTE SELL / HOLD & MONITOR / PART-TRIM."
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
