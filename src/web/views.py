"""HTML renderers for the 3-page local Portfolio & Goal Advisor web application."""

import html
import json
import math


def _e(val: object) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _inr(val: float | int, signed: bool = False) -> str:
    v = float(val or 0.0)
    if signed:
        return f"Rs. {v:+,.0f}"
    return f"Rs. {v:,.0f}"


def _badge_for_action(action_kind: str, label: str) -> str:
    cls_map = {
        "SELL": "badge-sell",
        "TRIM": "badge-trim",
        "INVEST": "badge-invest",
        "HOLD": "badge-hold",
    }
    cls = cls_map.get(action_kind, "badge-neutral")
    return f'<span class="badge {cls}">{_e(label)}</span>'


def _render_sip_badge(sip_kind: str, sip_call: str, sip_reason: str = "") -> str:
    cls_map = {
        "CONTINUE": "badge-hold",
        "PAUSE": "badge-trim",
        "STOP": "badge-sell",
    }
    cls = cls_map.get(str(sip_kind or "").upper(), "badge-neutral")
    lbl = sip_call or f"SIP: {sip_kind or 'PAUSE'}"
    rsn = str(sip_reason or "").strip()
    rsn_html = f'<div class="muted" style="font-size:11px;margin-top:2px">{_e(rsn)}</div>' if rsn else ""
    return f'<div style="margin-bottom:4px" title="{_e(rsn)}"><span class="badge {cls}">{_e(lbl)}</span>{rsn_html}</div>'


def _render_llm_selector_options(llm_info: dict | None) -> str:
    info = llm_info or {}
    default_id = str(info.get("default_provider") or "ollama").strip().lower()
    providers = info.get("providers") or []
    ready_opts: list[str] = []
    other_opts: list[str] = []

    for p in providers:
        if not p.get("enabled", True):
            continue
        pid = str(p.get("id") or "").strip()
        lbl = str(p.get("label") or pid).strip()
        kind = str(p.get("kind") or "")
        model = str(p.get("model") or "").strip()
        sel_flag = pid == default_id
        if kind == "ollama":
            avail_m = [str(m) for m in (p.get("available_models") or []) if m]
            if avail_m:
                auto_sel = " selected" if sel_flag and not model else ""
                ready_opts.append(
                    f'<option value="{_e(pid)}::"{auto_sel}>{_e(lbl)} · Auto ({_e(avail_m[0])})</option>'
                )
                for mname in avail_m:
                    m_sel = " selected" if sel_flag and model == mname else ""
                    ready_opts.append(
                        f'<option value="{_e(pid)}::{_e(mname)}"{m_sel}>{_e(lbl)} · {_e(mname)}</option>'
                    )
            else:
                other_opts.append(
                    f'<option value="{_e(pid)}::{_e(model)}">{_e(lbl)} (Offline / Check Ollama)</option>'
                )
        else:
            if p.get("ready"):
                sel_attr = " selected" if sel_flag else ""
                ready_opts.append(
                    f'<option value="{_e(pid)}::{_e(model)}"{sel_attr}>{_e(lbl)} · {_e(model)}</option>'
                )
            else:
                other_opts.append(
                    f'<option value="{_e(pid)}::{_e(model)}" disabled>{_e(lbl)} · {_e(model)} (No API Key — Setup in Settings)</option>'
                )

    if not ready_opts and not other_opts:
        return '<option value="ollama::">Local Ollama (Auto)</option>'
    return "".join(ready_opts + other_opts)


def _stock_search_blob(
    symbol: str,
    company_name: str = "",
    broker_symbol: str = "",
    isin: str = "",
    extra_codes: str = "",
) -> str:
    parts = [symbol or "", company_name or "", broker_symbol or "", isin or "", extra_codes or ""]
    return " ".join(p.strip().upper() for p in parts if p and str(p).strip())


def _render_stock_title(
    symbol: str,
    company_name: str = "",
    broker_symbol: str = "",
    isin: str = "",
    extra_codes: str = "",
    broker: str = "",
    subtitle: str = "",
) -> str:
    """Render full company name + NSE & broker-specific short symbols + ISIN hover tooltip."""
    sym = str(symbol or "").strip()
    comp = str(company_name or "").strip()
    bsym = str(broker_symbol or "").strip()
    isin_s = str(isin or "").strip()
    xcodes = str(extra_codes or "").strip()
    sub_s = str(subtitle or "").strip()

    disp_name = comp or sym
    isin_attrs = f' class="has-isin" data-isin="{_e(isin_s)}" title="ISIN: {_e(isin_s)}"' if isin_s else ""
    name_html = f'<strong{isin_attrs}>{_e(disp_name)}</strong>'

    code_pills = [f'<span class="code-pill"{isin_attrs}>NSE: {_e(sym)}</span>']
    if xcodes:
        code_pills.append(f'<span class="code-pill code-pill-broker">{_e(xcodes)}</span>')
    elif bsym:
        b_low = str(broker or "").lower()
        brk_tag = "ICICI" if "icici" in b_low else ("Kite" if "zerodha" in b_low else "Broker")
        code_pills.append(f'<span class="code-pill code-pill-broker">{brk_tag}: {_e(bsym)}</span>')

    sub_html = f'<div class="muted">{_e(sub_s)}</div>' if sub_s else ""
    return (
        f'<div class="stock-title-wrap">'
        f'{name_html}'
        f'<div class="stock-codes">{"".join(code_pills)}</div>'
        f'{sub_html}'
        f'</div>'
    )


def _broker_group(broker: str) -> str:
    low = str(broker or "").lower()
    if "icici" in low:
        return "ICICI Direct"
    if "zerodha" in low:
        return "Zerodha"
    return str(broker or "Other")


def _render_broker_badge(broker: str, b_short: str = "") -> str:
    """Render color-coded ICICI Direct vs Zerodha broker + PAN owner pill."""
    brk = str(broker or "").strip() or "Other"
    low = brk.lower()
    owner = str(b_short).split("(", 1)[0].strip() if b_short and "(" in str(b_short) else ""
    if "icici" in low:
        cls = "badge-broker-icici"
        lbl = f"ICICI Direct · {owner} PAN" if owner else "ICICI Direct"
    elif "zerodha" in low:
        cls = "badge-broker-zerodha"
        lbl = f"{brk} · {owner} PAN" if owner else brk
    else:
        cls = "badge-neutral"
        lbl = b_short or brk
    return f'<span class="badge {cls}">{_e(lbl)}</span>'


def _badge_for_verdict(verdict: str, symbol: str = "", summary: str = "") -> str:
    u = str(verdict).upper()
    if "OUTPERFORMER" in u or "STRONG" in u or "KEEP" in u or "QUALITY DIP" in u:
        cls = "badge-hold"
    elif "UNDERPERFORMER" in u or "WATCH" in u or "WEAK" in u or "HARVEST" in u or "PRUNE" in u:
        cls = "badge-sell"
    elif "REVIEW" in u or "TRIM" in u or "NEUTRAL" in u:
        cls = "badge-trim"
    else:
        cls = "badge-neutral"
    if symbol:
        return (
            f'<button type="button" class="badge {cls} badge-btn" '
            f'title="Click to see how { _e(verdict) } was scored" '
            f'onclick="explainSignal({_e(json.dumps(symbol))}, {_e(json.dumps(verdict))}, {_e(json.dumps(summary))}, {_e(json.dumps(verdict))})">'
            f'{_e(verdict)} ⓘ</button>'
        )
    return f'<span class="badge {cls}">{_e(verdict)}</span>'


def _render_signal_pills(symbol: str, verdict: str, summary: str) -> str:
    """Split `|`-delimited stock signal summary into interactive clickable explainer pills."""
    raw = str(summary or "").strip()
    if not raw:
        return '<span class="muted">-</span>'
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    pills = []
    for tok in parts:
        u = tok.upper()
        cls = "sig-pill"
        if any(k in u for k in ("NEGEPS", "RICH P/E", "(-", "<200DMA -1", "<200DMA -2", "<200DMA -3", "52W -3", "52W -4", "52W -5")):
            cls += " sig-pill-warn"
        elif any(k in u for k in ("<=SEC", ">200DMA", "(+", "FCF +")):
            cls += " sig-pill-good"
        pills.append(
            f'<button type="button" class="{cls}" title="Click to explain: {_e(tok)}" '
            f'onclick="explainSignal({_e(json.dumps(symbol))}, {_e(json.dumps(verdict))}, {_e(json.dumps(raw))}, {_e(json.dumps(tok))})">'
            f'{_e(tok)}</button>'
        )
    return f'<div class="sig-pills">{"".join(pills)}</div>'


def _render_ai_gist_chip(ai_v: dict | None, symbol: str) -> str:
    """Render inline Quantitative + AI decision gist chip linking to `/ai-audit#ai-res-<SYMBOL>`."""
    if not ai_v:
        return ""
    call = str(ai_v.get("call") or "REVIEW").upper()
    q_call = str(ai_v.get("quant_call") or "").upper()
    q_score = ai_v.get("quant_score")
    q_kind = str(ai_v.get("quant_action_kind") or call).upper()
    c_kind = str(ai_v.get("consistency_kind") or "")
    cov = ai_v.get("coverage_pct")
    cls_map = {
        "SELL": "badge-sell",
        "TRIM": "badge-trim",
        "VERIFY": "badge-neutral",
        "HOLD": "badge-hold",
    }
    badge_cls = cls_map.get(q_kind, cls_map.get(call, "badge-neutral"))
    summary_txt = str(ai_v.get("summary") or "")
    if len(summary_txt) > 95:
        summary_txt = summary_txt[:92].rstrip() + "..."
    stale_tag = ' <span class="badge badge-trim">Stale &gt;7d</span>' if ai_v.get("is_stale") else ""
    cov_tag = f" · Cov {cov}%" if cov is not None else ""

    if q_call and q_score is not None and c_kind in (
        "HEDGED_RESOLVED", "QUANT_OVERRIDE", "QUANT_OVERRIDE_HOLD", "CORE_CONFLICT", "INSUFFICIENT_DATA"
    ):
        label = f"Quant: {q_call} ({q_score}/100{cov_tag}) · AI: {call} ↗"
    elif q_score is not None:
        label = f"AI: {call} · Quant {q_score}/100{cov_tag} ↗"
    else:
        label = f"AI: {call} ↗"

    return (
        f'<div class="ai-gist">'
        f'<a href="/ai-audit#ai-res-{_e(symbol)}" class="badge {badge_cls}" style="text-decoration:none" '
        f'title="Open full IPS [1.3.D] Quantitative + AI audit for {_e(symbol)}">{_e(label)}</a>'
        f'{stale_tag}'
        f'<span class="muted">{_e(summary_txt)}</span>'
        f'</div>'
    )


def _broker_action_buttons(
    broker: str,
    symbol: str,
    txn_type: str,
    qty: int,
    price: float,
    label: str = "",
) -> str:
    """Render direct Zerodha Kite or ICICI Direct execution controls for a stock row."""
    clean_sym = _e(symbol)
    clean_txn = "BUY" if txn_type.upper() == "BUY" else "SELL"
    qty_i = max(1, int(qty))
    is_zerodha = "zerodha" in broker.lower()

    if is_zerodha:
        btn_cls = "btn-kite-buy" if clean_txn == "BUY" else "btn-kite-sell"
        btn_txt = label or f"Kite {clean_txn} {qty_i}"
        return (
            f'<div class="action-btns">'
            f'<button type="button" class="btn-xs {btn_cls}" '
            f'onclick="executeKiteOrder(\'{clean_sym}\', \'{clean_txn}\', {qty_i}, {price:.2f})">'
            f'{_e(btn_txt)}</button>'
            f'<label class="basket-chk" title="Add to multi-stock Zerodha Kite basket">'
            f'<input type="checkbox" class="kite-basket-cb" '
            f'data-symbol="{clean_sym}" data-txn="{clean_txn}" data-qty="{qty_i}" data-price="{price:.2f}"> '
            f'Basket</label>'
            f'</div>'
        )

    btn_cls = "btn-icici-buy" if clean_txn == "BUY" else "btn-icici-sell"
    btn_txt = label or f"ICICI {clean_txn} {qty_i}"
    return (
        f'<div class="action-btns">'
        f'<button type="button" class="btn-xs {btn_cls}" '
        f'onclick="executeIciciOrder(\'{clean_sym}\', \'{clean_txn}\', {qty_i}, {price:.2f})">'
        f'{_e(btn_txt)}</button>'
        f'</div>'
    )


_BASE_CSS = """
:root {
  --bg: #f4f6fa;
  --surface: #ffffff;
  --border: #e2e8f0;
  --text: #0f172a;
  --muted: #64748b;
  --accent: #2563eb;
  --accent-soft: #eff6ff;
  --green: #047857;
  --green-soft: #ecfdf5;
  --red: #b91c1c;
  --red-soft: #fef2f2;
  --amber: #b45309;
  --amber-soft: #fffbeb;
  --kite: #ff5722;
  --icici: #9a3412;
  --coin: #387ed1;
}
* { box-sizing: border-box; }
html, body {
  max-width: 100%;
  overflow-x: hidden;
}
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 50;
  background: #0f172a;
  color: #f8fafc;
  border-bottom: 1px solid #1e293b;
}
.topbar-inner {
  width: 100%;
  max-width: min(96vw, 1680px);
  margin: 0 auto;
  padding: 6px clamp(12px, 2vw, 24px);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 56px;
  flex-wrap: wrap;
}
.brand {
  font-weight: 700;
  font-size: 15px;
  letter-spacing: -0.01em;
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}
.brand-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: #1e293b;
  color: #93c5fd;
}
.nav {
  display: flex;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  scrollbar-width: none;
}
.nav::-webkit-scrollbar { display: none; }
.nav a {
  color: #cbd5e1;
  text-decoration: none;
  font-size: 13px;
  font-weight: 600;
  padding: 7px 12px;
  border-radius: 8px;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background 0.15s, color 0.15s;
}
.nav a:hover { background: #1e293b; color: #ffffff; }
.nav a.active { background: var(--accent); color: #ffffff; }
.topbar-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}
.btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 13px;
  border-radius: 8px;
  border: 1px solid transparent;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: none;
}
.btn-primary { background: var(--accent); color: #ffffff; }
.btn-primary:hover { background: #1d4ed8; }
.btn-outline { background: var(--surface); color: var(--text); border-color: var(--border); }
.btn-outline:hover { background: #f8fafc; }
.btn-dark { background: #1e293b; color: #f8fafc; border-color: #334155; }
.btn-dark:hover { background: #334155; }
.btn:disabled { opacity: 0.6; cursor: wait; }

.container {
  width: 100%;
  max-width: min(96vw, 1680px);
  margin: 0 auto;
  padding: 20px clamp(12px, 2vw, 24px) 56px;
}
.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
.page-title { margin: 0; font-size: clamp(19px, 2vw, 23px); font-weight: 700; letter-spacing: -0.02em; }
.page-sub { margin: 4px 0 0; font-size: 13px; color: var(--muted); }

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 14px;
  margin-bottom: 20px;
}
.kpi-grid-ai {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 145px), 1fr));
  gap: 10px;
  margin-bottom: 16px;
}
@media (min-width: 1200px) {
  .kpi-grid-ai {
    grid-template-columns: repeat(8, minmax(105px, 1fr)) minmax(185px, 1.4fr);
  }
}
.kpi-tile.active {
  border-color: #0f172a;
  background: #f8fafc;
  box-shadow: 0 0 0 2px rgba(15, 23, 42, 0.14);
}
.kpi-tile.active .tile-arrow {
  background: #0f172a;
  color: #ffffff;
}
.kpi-grid > *, .grid-2 > *, .pie-layout > * { min-width: 0; }
.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 15px 16px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.kpi-tile {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  color: inherit;
  text-decoration: none;
  cursor: pointer;
  transition: transform 0.14s ease, box-shadow 0.14s ease, border-color 0.14s ease;
}
.kpi-tile:hover, .kpi-tile:focus-visible {
  transform: translateY(-2px);
  border-color: #93c5fd;
  box-shadow: 0 8px 18px rgba(37, 99, 235, 0.10);
  outline: none;
}
.kpi-tile-featured {
  border-color: #93c5fd;
  background: linear-gradient(135deg, #ffffff 0%, #eff6ff 100%);
}
.tile-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.tile-arrow { font-size: 11px; font-weight: 700; color: var(--accent); background: #dbeafe; padding: 2px 7px; border-radius: 999px; white-space: nowrap; }
.tile-sublinks { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
.tile-mini-pill {
  display: inline-block;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 6px;
  text-decoration: none;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #1e293b;
}
.tile-mini-pill:hover { border-color: var(--accent); color: var(--accent); }
.tile-mini-sell { background: #fef2f2; color: #991b1b; border-color: #fecaca; }
.tile-mini-trim { background: #fffbeb; color: #92400e; border-color: #fde68a; }
.kpi-label { font-size: 11.5px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
.kpi-val { font-size: clamp(18px, 1.8vw, 22px); font-weight: 700; margin-top: 6px; font-variant-numeric: tabular-nums; }
.kpi-note { font-size: 12px; color: var(--muted); margin-top: 4px; }

.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr));
  gap: 16px;
  margin-bottom: 20px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 18px;
  margin-bottom: 18px;
  min-width: 0;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.card-title { margin: 0; font-size: 16px; font-weight: 700; }
.card-sub { margin: 2px 0 0; font-size: 12.5px; color: var(--muted); }

.table-wrap {
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  border: 1px solid var(--border);
  border-radius: 10px;
}
table { width: 100%; border-collapse: collapse; font-size: 13px; background: var(--surface); }
th {
  text-align: left;
  background: #f8fafc;
  color: #475569;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  padding: 9px 11px;
  border-bottom: 1px solid var(--border);
  white-space: normal;
  line-height: 1.25;
}
td {
  padding: 9px 11px;
  border-bottom: 1px solid #f1f5f9;
  vertical-align: top;
}
tr:last-child td { border-bottom: none; }
tr:hover td { background: #fafcff; }
.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.pos { color: var(--green); font-weight: 600; }
.neg { color: var(--red); font-weight: 600; }
.muted { color: var(--muted); font-size: 12px; }
.sig { font-size: 11.5px; color: #334155; max-width: 100%; line-height: 1.4; }

.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}
.badge-sell { background: var(--red-soft); color: var(--red); border: 1px solid #fecaca; }
.badge-trim { background: var(--amber-soft); color: var(--amber); border: 1px solid #fde68a; }
.badge-invest { background: var(--accent-soft); color: var(--accent); border: 1px solid #bfdbfe; }
.badge-hold { background: var(--green-soft); color: var(--green); border: 1px solid #a7f3d0; }
.badge-neutral { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }
.badge-broker-icici { background: #fff7ed; color: #9a3412; border: 1px solid #fdba74; }
.badge-broker-zerodha { background: #eef6ff; color: #1d4ed8; border: 1px solid #93c5fd; }
.study-jump {
  background: none;
  border: none;
  padding: 0;
  margin-top: 3px;
  color: var(--accent);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  text-decoration: underline;
  display: inline-block;
}
.study-jump:hover { color: #1e40af; }
.th-jump {
  background: none;
  border: none;
  padding: 0;
  font: inherit;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--accent);
  cursor: pointer;
  text-decoration: underline;
}
tr.mf-row-flash td, .card.mf-row-flash {
  background: #fef9c3 !important;
  transition: background-color 0.4s ease;
}

.alert-list { display: flex; flex-direction: column; gap: 9px; }
.alert-item {
  padding: 10px 13px;
  border-radius: 9px;
  border-left: 4px solid var(--accent);
  background: var(--accent-soft);
  font-size: 13px;
}
.alert-warn { border-left-color: var(--amber); background: var(--amber-soft); }
.alert-crit { border-left-color: var(--red); background: var(--red-soft); }
.alert-ok { border-left-color: var(--green); background: var(--green-soft); }

.alloc-bar-bg {
  width: 100%;
  height: 8px;
  background: #e2e8f0;
  border-radius: 999px;
  overflow: hidden;
  margin-top: 5px;
}
.alloc-bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
.pie-layout {
  display: grid;
  grid-template-columns: minmax(185px, 225px) minmax(0, 1fr);
  gap: 18px;
  align-items: center;
}
.pie-box { position: relative; text-align: center; }
.pie-svg { width: 100%; max-width: 225px; height: auto; display: block; margin: 0 auto; }
.pie-slice {
  cursor: pointer;
  transition: transform 0.14s ease, opacity 0.14s ease;
  transform-origin: 120px 120px;
}
.pie-slice:hover, .pie-slice.active { transform: scale(1.04); }
.alloc-dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 3px;
  margin-right: 6px;
  vertical-align: middle;
}
tr.alloc-row { cursor: pointer; }
tr.alloc-row.active td { background: #eff6ff; }
@media (max-width: 720px) {
  .pie-layout { grid-template-columns: 1fr; }
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 16px;
  margin-bottom: 16px;
}
.pill-group { display: flex; flex-wrap: wrap; gap: 6px; }
.filter-pill {
  padding: 6px 11px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: #f8fafc;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  color: #334155;
}
.filter-pill.active { background: #0f172a; color: #ffffff; border-color: #0f172a; }
.input-sm {
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--border);
  font-size: 12.5px;
  min-width: 170px;
}

.action-btns { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.btn-xs {
  padding: 4px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 700;
  border: 1px solid transparent;
  cursor: pointer;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
.btn-kite-sell { background: #fff1ed; color: #c2410c; border-color: #fed7aa; }
.btn-kite-sell:hover { background: #ff5722; color: #ffffff; }
.btn-kite-buy { background: #ecfdf5; color: #047857; border-color: #a7f3d0; }
.btn-kite-buy:hover { background: #059669; color: #ffffff; }
.btn-icici-sell { background: #fef2f2; color: #9a3412; border-color: #fecaca; }
.btn-icici-sell:hover { background: #9a3412; color: #ffffff; }
.btn-icici-buy { background: #eff6ff; color: #1d4ed8; border-color: #bfdbfe; }
.btn-icici-buy:hover { background: #1d4ed8; color: #ffffff; }
.btn-coin { background: #eef6ff; color: #1d4ed8; border-color: #bfdbfe; }
.btn-coin:hover { background: var(--coin); color: #ffffff; }
.btn-copy { background: #f8fafc; color: #334155; border-color: #cbd5e1; }
.btn-copy:hover { background: #e2e8f0; }
.th-has-tip { cursor: help; }
.th-tip-lbl { text-decoration: underline dotted #94a3b8; text-underline-offset: 3px; }
.th-help-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  margin-left: 3px;
  border-radius: 999px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #475569;
  font-size: 9.5px;
  font-weight: 700;
  line-height: 1;
  cursor: pointer;
  vertical-align: middle;
  padding: 0;
  text-transform: none;
}
.th-help-btn:hover { background: var(--accent); color: #ffffff; border-color: var(--accent); }

.basket-chk { font-size: 11px; color: var(--muted); display: inline-flex; align-items: center; gap: 3px; cursor: pointer; }
.broker-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  border-radius: 12px;
  margin-bottom: 16px;
}

.upload-zone {
  border: 1.5px dashed #94a3b8;
  border-radius: 10px;
  padding: 14px;
  background: #f8fafc;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.toast {
  position: fixed;
  bottom: 20px;
  right: 20px;
  background: #0f172a;
  color: #f8fafc;
  padding: 11px 16px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 500;
  box-shadow: 0 10px 25px rgba(15, 23, 42, 0.25);
  display: none;
  z-index: 100;
  max-width: 440px;
}
.toast.show { display: block; }
.badge-btn { cursor: pointer; font-family: inherit; }
.badge-btn:hover { filter: brightness(0.95); }
.sig-pills { display: flex; flex-wrap: wrap; gap: 4px; max-width: 100%; }
.sig-pill {
  background: #f1f5f9;
  color: #1e293b;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  line-height: 1.35;
}
.sig-pill:hover { background: #e2e8f0; border-color: #94a3b8; }
.sig-pill-good { background: #ecfdf5; color: #065f46; border-color: #a7f3d0; }
.sig-pill-good:hover { background: #d1fae5; }
.sig-pill-warn { background: #fffbeb; color: #92400e; border-color: #fde68a; }
.sig-pill-warn:hover { background: #fef3c7; }
.ai-gist { margin-top: 5px; font-size: 11.5px; line-height: 1.4; display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.sig-explain-box:target { outline: 2px solid var(--accent); background: #eff6ff; }

.modal-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.55);
  display: none;
  align-items: center;
  justify-content: center;
  padding: 16px;
  z-index: 200;
}
.modal-backdrop.open { display: flex; }
.modal-card {
  background: var(--surface);
  border-radius: 14px;
  max-width: 680px;
  width: 100%;
  max-height: 85vh;
  overflow-y: auto;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.35);
  border: 1px solid var(--border);
}
.modal-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 14px 18px;
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  background: var(--surface);
}
.modal-body { padding: 16px 18px; display: flex; flex-direction: column; gap: 10px; }
.sig-explain-box {
  padding: 10px 12px;
  border-radius: 9px;
  border: 1px solid var(--border);
  background: #f8fafc;
}
.sig-explain-box.focused { border-color: var(--accent); background: var(--accent-soft); }
.stock-title-wrap { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; }
.stock-codes { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.code-pill {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-weight: 600;
  background: #f1f5f9;
  color: #334155;
  border: 1px solid var(--border);
}
.code-pill-broker {
  background: #eef2ff;
  color: #3730a3;
  border-color: #c7d2fe;
}
.has-isin {
  position: relative;
  cursor: help;
  text-decoration: underline dotted #94a3b8;
  text-underline-offset: 3px;
}
@media (hover: hover) {
  .has-isin:hover::after,
  .has-isin:focus-visible::after {
    content: "ISIN: " attr(data-isin);
    position: absolute;
    left: calc(100% + 6px);
    top: 50%;
    transform: translateY(-50%);
    z-index: 60;
    background: #0f172a;
    color: #f8fafc;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px;
    font-weight: 600;
    padding: 4px 8px;
    border-radius: 6px;
    white-space: nowrap;
    box-shadow: 0 8px 18px rgba(15, 23, 42, .22);
    pointer-events: none;
  }
}
.ai-quant-col { min-width: 310px; }
.ai-details summary {
  cursor: pointer;
  list-style: none;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
}
.ai-details summary::-webkit-details-marker { display: none; }
.ai-details summary::after {
  content: "Show AI Output ▾";
  font-size: 11px;
  font-weight: 600;
  color: var(--accent);
}
.ai-details[open] summary::after { content: "Hide AI Output ▴"; }
.ai-answer-body {
  white-space: pre-wrap;
  font-size: 12.5px;
  line-height: 1.45;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
  max-height: 240px;
  overflow-y: auto;
}

@media (max-width: 1366px) {
  .topbar-inner { padding: 6px 14px; }
  .nav a { padding: 6px 10px; font-size: 12.5px; }
  table { font-size: 12.5px; }
  th, td { padding: 8px 9px; }
}

@media (max-width: 1024px) {
  .grid-2 { grid-template-columns: 1fr; }
  .pie-layout { grid-template-columns: minmax(170px, 210px) minmax(0, 1fr); gap: 14px; }
  .toolbar { align-items: stretch; }
  .toolbar .input-sm { min-width: 0; width: 100%; }
}

@media (max-width: 768px) {
  .topbar { position: static; }
  .topbar-inner { gap: 8px; padding: 10px 12px; }
  .nav {
    order: 3;
    width: 100%;
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 5px;
    overflow-x: visible;
    padding-top: 4px;
  }
  .nav a {
    text-align: center;
    padding: 7px 6px;
    font-size: 11.5px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .pie-layout { grid-template-columns: 1fr; }
  .pie-svg { max-width: 195px; }
  .broker-bar { flex-direction: column; align-items: flex-start; }
  .broker-bar .input-sm { width: 100%; min-width: 0; }
  .table-wrap { border: none; background: transparent; overflow-x: visible; }
  table.mob-cards { background: transparent; }
  table.mob-cards thead { display: none; }
  table.mob-cards tbody { display: flex; flex-direction: column; gap: 10px; }
  table.mob-cards tr {
    display: block;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    overflow: hidden;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  table.mob-cards td {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 10px;
    width: 100%;
    padding: 8px 12px;
    border-bottom: 1px dashed #e2e8f0;
    text-align: right;
    white-space: normal;
  }
  table.mob-cards td:last-child { border-bottom: none; }
  table.mob-cards td:first-child {
    display: block;
    background: #f8fafc;
    border-bottom: 1px solid var(--border);
    text-align: left;
    font-size: 13.5px;
    padding: 10px 12px;
  }
  table.mob-cards td:first-child::before { display: none; content: none; }
  table.mob-cards td:not(:first-child)::before {
    content: attr(data-label);
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted);
    text-align: left;
    flex: 0 0 auto;
    max-width: 44%;
    padding-top: 2px;
  }
  table.mob-cards td.mob-block {
    display: block;
    text-align: left;
  }
  table.mob-cards td.mob-block::before {
    display: block;
    max-width: 100%;
    margin-bottom: 5px;
  }
  table.mob-cards td[colspan] {
    display: block;
    text-align: center;
  }
  table.mob-cards td[colspan]::before { display: none; content: none; }
  table.mob-cards td input, table.mob-cards td select {
    width: 100%;
    min-width: 0;
    font-size: 14px;
  }
  .btn-xs { padding: 6px 10px; font-size: 12px; }
  .filter-pill { padding: 7px 11px; font-size: 12px; }
}

@media (max-width: 600px) {
  .container { padding: 12px 10px 44px; }
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .card { padding: 13px 12px; border-radius: 10px; margin-bottom: 14px; }
  .btn { padding: 7px 11px; font-size: 12px; }
  .badge { white-space: normal; word-break: break-word; line-height: 1.25; text-align: left; }
  .toast { left: 12px; right: 12px; bottom: 12px; max-width: none; }
}

@media (max-width: 480px) {
  .nav { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

@media (max-width: 400px) {
  .kpi-grid { grid-template-columns: 1fr; }
}
"""

_COMMON_JS = r"""
function showToast(msg, ms = 3800) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.remove('show'), ms);
}

async function copyText(txt, toastMsg) {
  try {
    await navigator.clipboard.writeText(txt);
    showToast(toastMsg || ('Copied: ' + txt));
  } catch (err) {
    showToast('Ready: ' + txt);
  }
}

async function _pollRefreshJob(jobId, btn, idleLabel, onDone) {
  const t0 = Date.now();
  while (true) {
    await new Promise(r => setTimeout(r, 1500));
    const sec = Math.max(1, Math.round((Date.now() - t0) / 1000));
    if (btn) btn.textContent = 'Refreshing... (' + sec + 's)';
    const stRes = await fetch('/api/refresh-status?id=' + encodeURIComponent(jobId));
    const st = await stRes.json();
    if (!stRes.ok) throw new Error(st.error || 'Status check failed');
    if (st.status === 'done') {
      if (onDone) onDone(st.result || {});
      return;
    }
    if (st.status === 'error') {
      throw new Error(st.error || 'Refresh failed');
    }
  }
}

async function refreshLiveMarket() {
  if (window.__refreshLiveBusy) return;
  window.__refreshLiveBusy = true;
  const btn = document.getElementById('btn-refresh-live');
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Starting refresh...';
  }
  showToast('Fetching live NAVs, prices, NSE P/E, FII/DII, and Screener YoY in background...', 15000);
  try {
    const res = await fetch('/api/refresh?async=1', { method: 'POST' });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || 'Refresh failed');
    if (data.status === 'running' && data.job_id) {
      await _pollRefreshJob(data.job_id, btn, 'Refresh Live Prices & YoY', () => {
        showToast('Refreshed! Reloading page with live market data...');
      });
    } else {
      showToast('Refreshed! Reloading page with live market data...');
    }
    setTimeout(() => window.location.reload(), 500);
  } catch (err) {
    showToast('Refresh error: ' + err.message, 6000);
    window.__refreshLiveBusy = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Refresh Live Prices & YoY';
    }
  }
}

function submitKiteBasketPayload(orders) {
  const keyInput = document.getElementById('kite-api-key');
  const apiKey = (keyInput ? keyInput.value : (localStorage.getItem('kite_api_key') || '')).trim();
  if (apiKey) {
    localStorage.setItem('kite_api_key', apiKey);
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = 'https://kite.zerodha.com/connect/basket';
    form.target = '_blank';
    const fKey = document.createElement('input');
    fKey.type = 'hidden';
    fKey.name = 'api_key';
    fKey.value = apiKey;
    const fData = document.createElement('input');
    fData.type = 'hidden';
    fData.name = 'data';
    fData.value = JSON.stringify(orders);
    form.appendChild(fKey);
    form.appendChild(fData);
    document.body.appendChild(form);
    form.submit();
    document.body.removeChild(form);
    showToast('Sent ' + orders.length + ' order(s) to Zerodha Kite Basket.');
    return true;
  }
  return false;
}

function executeKiteOrder(symbol, txnType, qty, price) {
  const order = [{
    variety: 'regular',
    exchange: 'NSE',
    tradingsymbol: symbol,
    transaction_type: txnType,
    quantity: qty,
    order_type: 'MARKET',
    product: 'CNC'
  }];
  if (submitKiteBasketPayload(order)) return;
  const ticket = `NSE:${symbol} | ${txnType} ${qty} shares | MARKET | CNC (LTP ~Rs. ${price})`;
  copyText(ticket, 'Copied Kite ticket & opening Zerodha Kite: ' + ticket);
  const url = txnType === 'SELL' ? 'https://kite.zerodha.com/holdings' : 'https://kite.zerodha.com/orders';
  window.open(url, '_blank', 'noopener');
}

function executeIciciOrder(symbol, txnType, qty, price) {
  const ticket = `ICICI Direct | NSE:${symbol} | ${txnType} ${qty} shares | Delivery (LTP ~Rs. ${price})`;
  copyText(ticket, 'Copied ICICI order ticket & opening ICICI Direct: ' + ticket);
  window.open('https://secure.icicidirect.com', '_blank', 'noopener');
}

function executeCoinAction(schemeName, actionNote) {
  copyText(schemeName, 'Copied scheme & opening Zerodha Coin: ' + actionNote);
  window.open('https://coin.zerodha.com/funds', '_blank', 'noopener');
}

function executeIciciMfSwitch(schemeName, unitsStr) {
  const note = `SWITCH ${unitsStr} units | ${schemeName} -> Direct Plan Growth`;
  copyText(note, 'Copied MF Switch instruction & opening ICICI Direct: ' + note);
  window.open('https://secure.icicidirect.com', '_blank', 'noopener');
}

document.addEventListener('DOMContentLoaded', () => {
  const keyInput = document.getElementById('kite-api-key');
  if (keyInput) {
    keyInput.value = localStorage.getItem('kite_api_key') || '';
    keyInput.addEventListener('change', () => {
      localStorage.setItem('kite_api_key', keyInput.value.trim());
      showToast('Saved Kite API key in browser storage.');
    });
  }
});

function closeSignalModal() {
  const el = document.getElementById('sig-modal');
  if (el) el.classList.remove('open');
}

function _describeSignalToken(tok) {
  const t = String(tok || '').trim();
  const u = t.toUpperCase();
  if (u === 'STRONG' || u.includes('QUALITY DIP') || u.includes('CONSOLIDATE')) {
    return {
      title: t,
      impact: 'Overall Score >= +2 (Strong Fundamental + Flow Backing)',
      meaning: 'Passed multi-factor Quality + Valuation + Institutional check. Do not panic-sell in a dip; wait for >200DMA recovery if temporarily below trendline.',
    };
  }
  if (u.includes('WATCH') || u.includes('WEAK') || u.includes('HARVEST') || u.includes('PRUNE')) {
    return {
      title: t,
      impact: 'Overall Score <= 0 (Weak Fundamentals / Earnings / Flows)',
      meaning: 'Too many negatives (negative EPS, low ROCE/growth, negative FCF + CFO, or institutional outflow). Candidate to harvest tax loss or prune clutter.',
    };
  }
  if (u.includes('NEUTRAL') || u.includes('REVIEW') || u.includes('TRIM')) {
    return {
      title: t,
      impact: 'Overall Score = +1 (Mixed)',
      meaning: 'Neither cleanly strong nor broken. Review quarterly KPIs or consider a 50% trim rather than an emotional full exit.',
    };
  }
  if (u.startsWith('NEGEPS')) {
    return {
      title: 'Negative Trailing EPS (-2 pts)',
      impact: '-2 Score Penalty',
      meaning: 'Company posted negative trailing 12-month earnings (net loss). High risk of capital trap unless clearly turning profitable.',
    };
  }
  if (u.startsWith('RICH P/E')) {
    return {
      title: t + ' (Expensive Valuation)',
      impact: '-1 Score Penalty (P/E > 65 or > 1.8x Sector P/E)',
      meaning: 'Valuation is stretched vs. peers/history. When combined with price near 52W peak and >= Rs. 15k profit, triggers 25% PART-TRIM profit-booking.',
    };
  }
  if (u.includes('<=SEC')) {
    return {
      title: t + ' (Fair / Attractive Valuation)',
      impact: '+1 Score Bonus (Stock P/E <= 1.15x Sector P/E)',
      meaning: 'Stock trades at or within 15% of its NSE industry P/E median (not overvalued vs. peers). Example: 23.4 <= 22.1 * 1.15 (= 25.4).',
    };
  }
  if (u.startsWith('P/E ')) {
    return {
      title: t + ' (Moderate Valuation)',
      impact: '0 Score (Between 1.15x and 1.8x Sector P/E)',
      meaning: 'Trades at a mild premium to sector P/E, not extreme enough to penalize.',
    };
  }
  if (u.startsWith('FII+DII')) {
    const plusMatch = t.match(/\(\+([0-9.]+)pp\)/);
    const minusMatch = t.match(/\((-([0-9.]+))pp\)/);
    let impact = 'Institutions >= 15% (+1 pt) · QoQ Neutral';
    let meaning = 'Combined Foreign (FII) + Domestic (DII/MF) ownership from NSE XBRL shareholding filings. >= 15% shows solid institutional sponsorship.';
    if (plusMatch) {
      impact = 'Institutions >= 15% (+1) & Accumulating (+' + plusMatch[1] + ' percentage points QoQ, +1)';
      meaning = 'Smart money (FIIs + MFs) increased their stake vs. the prior quarter — confirms institutional accumulation.';
    } else if (minusMatch) {
      impact = 'Institutional Outflow (' + minusMatch[1] + ' percentage points QoQ, -1)';
      meaning = 'FII+DII trimmed ownership compared to the previous quarter.';
    }
    return { title: t + ' (Institutional Ownership)', impact, meaning };
  }
  if (u.startsWith('ROCE ')) {
    const m = t.match(/ROCE\s+(-?[0-9.]+)%/i);
    const val = m ? parseFloat(m[1]) : null;
    let impact = '0 Score (10% <= ROCE < 15%)';
    if (val !== null && val >= 15) impact = '+1 Score (High Capital Efficiency >= 15%)';
    else if (val !== null && val < 10) impact = '-1 Score (Low Capital Efficiency < 10%)';
    return {
      title: t + ' (Return on Capital Employed - Screener)',
      impact,
      meaning: 'Pre-tax operating return earned on total debt + equity. Coffee Can benchmark is >= 15% (10-14.9% is decent/cyclical; < 10% destroys capital vs. FD/debt cost).',
    };
  }
  if (u.startsWith('ROE ')) {
    const m = t.match(/ROE\s+(-?[0-9.]+)%/i);
    const val = m ? parseFloat(m[1]) : null;
    let impact = '0 Score (8% <= ROE < 13%, Bank/NBFC Track)';
    if (val !== null && val >= 13) impact = '+1 Score (Bank/NBFC ROE >= 13%)';
    else if (val !== null && val < 8) impact = '-1 Score (Bank/NBFC ROE < 8%)';
    return {
      title: t + ' (Return on Equity - Bank/NBFC Track)',
      impact,
      meaning: 'Banks/NBFCs are exempt from ROCE & D/E (since customer deposits count as debt) and evaluated on ROE (>= 13% good) and 5Y Profit CAGR.',
    };
  }
  if (u.startsWith('S5Y ')) {
    const m = t.match(/S5Y\s+(-?[0-9.]+)%/i);
    const val = m ? parseFloat(m[1]) : null;
    let impact = '0 Score (5% to 11.9% CAGR)';
    if (val !== null && val >= 12) impact = '+1 Score (Strong Top-Line Compounding >= 12% CAGR)';
    else if (val !== null && val < 5) impact = 'Check Profit CAGR (-1 if both Sales & Profit < 5%)';
    return {
      title: t + ' (5-Year Sales Growth CAGR)',
      impact,
      meaning: 'Compounded annual revenue growth over 5 years on Screener. >= 10–12% confirms real market demand and business expansion.',
    };
  }
  if (u.startsWith('5Y P ')) {
    const m = t.match(/5Y P\s+(-?[0-9.]+)%/i);
    const val = m ? parseFloat(m[1]) : null;
    return {
      title: t + ' (5-Year Profit CAGR - Bank/NBFC)',
      impact: (val !== null && val >= 12) ? '+1 Score (Profit CAGR >= 12%)' : '0 Score (< 12% Profit CAGR)',
      meaning: 'Compounded 5-year net profit growth used for financial lenders.',
    };
  }
  if (u.startsWith('FCF ')) {
    const isPos = t.includes('+');
    return {
      title: t + ' (Trailing Free Cash Flow = CFO - Capex)',
      impact: isPos ? '+1 Score if CFO > 0 for 5 consecutive years' : '-1 Score only if CFO was also negative in >= 2 of last 5 years',
      meaning: isPos
        ? 'Business generates surplus cash after capital expenditure — self-funding growth without debt.'
        : 'Operating cash flow minus capex was negative in the latest year (common during heavy expansion/capex cycles or in Auto/Infra companies with captive financing arms like Ashok Leyland / Tata Motors). Verify Screener Cash Flow table to ensure multi-year CFO stays positive.',
    };
  }
  if (u.startsWith('52W ')) {
    const m = t.match(/52W\s+(-?[0-9.]+)%/i);
    const val = m ? parseFloat(m[1]) : null;
    return {
      title: t + ' (Drawdown from 52-Week High)',
      impact: (val !== null && val <= -35) ? '-1 Score (Deep Drawdown <= -35%)' : '0 Score (Above -35% Cutoff)',
      meaning: 'Current price distance below its 52-week NSE high. Deep >35% drops signal either cyclical sector weakness or structural derating.',
    };
  }
  if (u.includes('200DMA')) {
    const isAbove = t.startsWith('>');
    const m = t.match(/(-?[0-9.]+)%/);
    const val = m ? parseFloat(m[1]) : 0;
    return {
      title: t + ' (Price vs. 200-Day Moving Average)',
      impact: isAbove ? '+1 Score (In Uptrend >= 200-DMA)' : (val <= -10 ? '-1 Score (Downtrend <= -10% below 200-DMA)' : '0 Score (Mildly below 200-DMA)'),
      meaning: isAbove
        ? 'Stock trades above its 200-day moving average — institutional uptrend intact.'
        : 'Stock trades below its 200-day average (long-term trendline). Quality dips (<200DMA) should be HELD (not panic-sold), but pause averaging down until price stabilizes or reclaims 200-DMA.',
    };
  }
  return {
    title: t,
    impact: 'Signal Attribute',
    meaning: 'Quantitative screening signal from NSE/Yahoo/Screener.',
  };
}

function explainSignal(symbol, verdict, fullSummary, clickedToken) {
  const modal = document.getElementById('sig-modal');
  const titleEl = document.getElementById('sig-modal-title');
  const bodyEl = document.getElementById('sig-modal-body');
  if (!modal || !titleEl || !bodyEl) return;
  titleEl.textContent = symbol + ' · ' + verdict + ' Signal Breakdown';

  const parts = String(fullSummary || '').split('|').map(s => s.trim()).filter(Boolean);
  const allTokens = [verdict, ...parts.filter(p => p !== verdict)];
  const cards = allTokens.map(tok => {
    const info = _describeSignalToken(tok);
    const isFocused = tok === clickedToken;
    return `<div class="sig-explain-box ${isFocused ? 'focused' : ''}">` +
      `<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">` +
      `<strong>${_escHtml(info.title)}</strong>` +
      `<span class="badge ${isFocused ? 'badge-invest' : 'badge-neutral'}">${_escHtml(info.impact)}</span>` +
      `</div>` +
      `<div style="font-size:12.5px;color:#334155;margin-top:5px">${_escHtml(info.meaning)}</div>` +
      `</div>`;
  }).join('');

  bodyEl.innerHTML =
    `<div class="muted">Scoring model combines Valuation (P/E vs Sector), Smart Money (FII+DII, Promoters, Delivery), Screener YoY Endurance (ROCE/ROE, 5Y Sales, FCF), and Trend (52W drawdown &amp; 200-DMA).</div>` +
    cards;
  modal.classList.add('open');
}

function _escHtml(s) {
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

const _COL_GLOSSARY = {
  "segment": { s: "Asset Category", b: "Equity, Mutual Funds, Gold/Silver, FDs/Cash, Govt Savings", m: "Groups your wealth into asset buckets so you can balance growth (stocks/MFs) vs stability (debt/gold)." },
  "current value": { s: "Market Value Today", b: "Units × Latest Price / NAV", m: "What your holding is worth today if sold at current market prices." },
  "share": { s: "% of Total Portfolio", b: "Watch if any single bucket is >10% off target", m: "Shows how much of your total investable money sits in this bucket compared to your IPS target mix." },
  "target %": { s: "IPS Target Allocation %", b: "Follows your Equity/Debt/Gold mix", m: "Your ideal planned weight for each asset class based on time horizon and risk profile." },
  "alloc %": { s: "Suggested Split %", b: "Adds up to 100% of freed cash", m: "Recommended percentage of your sell proceeds or goal SIP to put into each ETF/asset." },
  "stock / mf / etf": { s: "Investment Holding Name", b: "Click tabs above for full actions", m: "Exact equity stock, mutual fund scheme, or exchange-traded fund held across your accounts." },
  "value": { s: "Market Value Today (Rs.)", b: "Qty × Current Price / NAV", m: "Total current rupee value of this position." },
  "action": { s: "Suggested Next Step", b: "HOLD / BUY / TRIM / SELL", m: "High-level recommendation combining fundamentals, valuation, tax rules, and goal plan." },
  "goal": { s: "Financial Goal", b: "Short (<3y), Medium (3–7y), Long (>7y)", m: "The future milestone (retirement, education, home, car) this money is earmarked for." },
  "target year": { s: "Year Money Is Needed", b: "Longer horizon allows more equity", m: "Calendar year when the goal starts; dictates how conservative or aggressive the fund mix should be." },
  "months left": { s: "Months Until Goal", b: "<24 mo triggers glide to Debt/Arbitrage", m: "Months remaining to the goal date. Within 24 months, gradually shift out of volatile equity." },
  "amount today (rs.)": { s: "Cost in Today's Rupees", b: "Before inflation compounding", m: "What the goal would cost if paid today, before adjusting for future price increases." },
  "inflation %": { s: "Expected Yearly Price Rise", b: "Usually 6% general · 8–10% education/medical", m: "Annual rate used to project what today's goal cost will grow into by Target Year." },
  "est. cost (rs.)": { s: "Inflation-Adjusted Future Cost", b: "Amount Today × (1 + Inflation)^Years", m: "Estimated rupee corpus actually needed in the Target Year." },
  "priority": { s: "Goal Urgency Rank", b: "1 = Must-Fund · Higher = Flexible", m: "Determines which goals get funded first when monthly SIP surplus is limited." },
  "funding source": { s: "How Goal Will Be Paid", b: "SIPs / Corpus / Existing MF", m: "Account or cashflow stream designated to fund this goal." },
  "status": { s: "Funding Health", b: "Funded = On Track · Shortfall = Top up", m: "Compares required monthly investment against what is allocated from your surplus." },
  "allocated sip": { s: "Monthly SIP Assigned", b: "Automated monthly Coin investment", m: "Monthly amount directed toward this goal out of your investable monthly surplus." },
  "recommended asset mix": { s: "Equity / Debt Split for Horizon", b: ">7y = 70–85% Eq · <3y = 100% Debt/Arb", m: "Balances growth needed vs downside protection as the goal approaches." },
  "preferred direct mf": { s: "Zero-Commission Fund Choice", b: "Always use Direct Plan", m: "Suggested low-fee Direct Mutual Fund category matched to the goal's risk." },
  "purchase name": { s: "Planned Big Spend", b: "E.g. Home/Car/Education fee", m: "Near-term lump-sum purchase tracked so money is kept safe in liquid/arbitrage funds." },
  "target date": { s: "Scheduled Payment Date", b: "Keep cash safe within 24 months", m: "When the lump-sum cash is needed." },
  "assigned corpus (rs.)": { s: "Money Earmarked for Purchase", b: "Matches planned purchase cost", m: "Savings already reserved so you don't accidentally invest it in risky stocks." },
  "purchase value": { s: "Estimated Spend Value", b: "Target cash needed", m: "Total expected outflow for this upcoming purchase." },
  "property name": { s: "Real Estate Asset", b: "Tracked in illiquid Net Worth", m: "Land/home/property holding tracked separately from liquid financial assets." },
  "lender / loan": { s: "Active Debt / EMI", b: "Compare interest rate vs post-tax FD/debt", m: "Existing loan tracked to decide whether to prepay early vs invest surplus." },
  "principal": { s: "Outstanding / Deposit Principal", b: "Original FD or remaining loan balance", m: "Base rupee amount earning interest (FD) or accruing interest (Loan)." },
  "rate %": { s: "Annual Interest Rate %", b: "Loans >8.5% compete with equity", m: "Interest rate paid on a loan or earned gross before tax on an FD." },
  "exit year": { s: "Target Payoff Year", b: "Planned debt-free year", m: "Year the loan ends or is targeted for full closure." },
  "planned prepay": { s: "Extra Prepayment Rule", b: "Reduces total interest outgo", m: "Planned accelerated payoff strategy or lump-sum allocation." },
  "sector / industry & stocks": { s: "Sector Exposure & Holdings", b: "Keep single sector <= 25–30% max", m: "Groups your equities by NSE/Screener industry so you spot hidden sector concentration." },
  "% of equities": { s: "Weight in Stock Portfolio", b: "Watch if >20–25% in one sector", m: "Percentage of your total direct stock value invested in this industry." },
  "sector status & sips": { s: "Concentration & Basket SIP Call", b: "Pause SIPs in crowded/weak sectors", m: "Tells whether adding more SIPs here improves diversification or increases concentration." },
  "symbol": { s: "Stock Ticker & Company Name", b: "Hover name for ISIN code", m: "Full company name plus NSE symbol and broker-specific ticker (ICICI/Kite). Hover to view unique ISIN." },
  "tax bucket": { s: "Owner PAN & Broker Account", b: "Self PAN vs Spouse PAN are taxed separately", m: "Shows which PAN/broker holds the shares and whether lots are Long-Term (>12m, LTCG) or Short-Term (<=12m, STCG)." },
  "qty & buy / ltp": { s: "Shares Held & Cost vs Market Price", b: "Compare Buy Avg vs LTP", m: "Total share count, average purchase price paid, and Latest Traded Price (LTP)." },
  "action & execute": { s: "Call & 1-Click Broker Order", b: "SELL / TRIM / HOLD + Basket ticket", m: "Exact shares to sell/hold, SIP decision badge (Continue/Pause/Stop), and order button for Kite/ICICI." },
  "value & inv": { s: "Current Value vs Invested Cost", b: "Inv = Total capital put in", m: "What the holding is worth today (top) vs original money invested (Inv)." },
  "profit (p&l)": { s: "Unrealized Profit or Loss", b: "Green = Profit · Red = Loss", m: "Paper gain/loss in rupees and %. Negative P&L in weak stocks can offset taxable capital gains." },
  "verdict": { s: "Fundamental Health Grade", b: "STRONG = Keep · WEAK/HARVEST = Exit", m: "Multi-factor grade combining ROE/ROCE endurance, valuation P/E, FCF, and institutional flows. Click to open full explainer." },
  "signals & ai gist": { s: "Financial Metrics & AI Second Opinion", b: "Click any metric pill to explain", m: "Compact pills for P/E, FII+DII flows, ROCE, 5Y Sales, Free Cash Flow, 200-DMA, and latest AI 1.3.D check." },
  "recommendation & execute": { s: "Action Call & Order Ticket", b: "Execute SELL/TRIM or Hold", m: "Shows exact units to sell/hold and links to open Kite/ICICI Direct order tickets." },
  "verdict, yoy signals & ai gist": { s: "Fundamentals, Multi-Year YoY & AI Gist", b: "Click pills for exact thresholds", m: "Combines multi-year financial ratios, institutional trend, and AI pre-exit verification." },
  "primary / small leg (qty / val / p&l)": { s: "Secondary / Smaller Account Holding", b: "Trim stub when tax-efficient", m: "Smaller lot of a stock held in another family/broker account." },
  "core / spouse leg (qty / val / p&l)": { s: "Primary / Larger Account Holding", b: "Keep core compounders in one place", m: "Main position of the same stock in the second broker/PAN account." },
  "order & execute": { s: "Shares to Trim & Broker Button", b: "Exact quantity to act on", m: "Recommended number of shares to sell/consolidate and direct order trigger." },
  "rationale": { s: "Plain-English Reasoning", b: "Why this action is recommended", m: "Explains the tax, fundamental, or concentration reason behind the call." },
  "stocks": { s: "Tickers in This Sector", b: "Shows constituent holdings", m: "Individual stocks contributing to this sector's exposure." },
  "scheme & layer": { s: "Mutual Fund, Broker, Plan & Strategy Role", b: "Direct (Zerodha) = 0% commission · Regular (ICICI) = ~0.9%/yr trail", m: "Scheme name, broker account badge, Direct vs Regular plan pill, and whether it acts as Core, Flexi/Mid/Small, or Thematic." },
  "situation (buy / cur / profit)": { s: "Invested Cost, Avg NAV vs Current NAV & P&L", b: "Cur NAV > Buy NAV = Profit", m: "Shows total market value, cost invested, units held, average purchase NAV vs today's NAV, and gain/loss." },
  "study 1: tax / switch": { s: "Tax & Broker Switch Impact", b: "Loss = Exit tax-free · Equity gain = Use Rs. 1.25L/yr LTCG · Direct = 0% fee", m: "Shows whether you can switch Regular->Direct tax-free now, book a loss offset, or already hold Direct. Click link to jump to B.1–B.4." },
  "study 2: varsity risk": { s: "Zerodha Varsity Peer Risk Score", b: "OUTPERFORMER / STEADY = Keep · UNDERPERFORMER = Replace", m: "Measures risk-adjusted performance (Rolling returns, Sharpe, Sortino, Down-Capture vs Nifty 50). Click to jump to B.5." },
  "study 3: passive / fee": { s: "Passive Index & Fee Efficiency Target", b: "Prefer Direct Index for Large-Cap & ETF for Gold/Silver", m: "Checks if a low-cost Direct Index fund (Nifty 50/500) or Liquid ETF beats paying Regular/FoF/active large-cap fees. Click to jump to D." },
  "consolidated call (score) & execute": { s: "Final Combined MF Call (0–100 Score)", b: "Reconciles Tax + Varsity + Passive", m: "Combines all 3 studies into one clear action (BUY/SIP, SELL/EXIT, PART-SWITCH, or HOLD) and ICICI/Coin execution buttons." },
  "scheme & target": { s: "Current Regular MF → Target Direct Replacement", b: "Move to zero-commission Direct plan", m: "Your current commission-paying Regular fund and the recommended Direct fund/ETF to switch proceeds into." },
  "units": { s: "Mutual Fund Units Held", b: "Value = Units × NAV", m: "Number of mutual fund units/shares currently in your account." },
  "total units": { s: "Total Units Held", b: "Compare with Switch Units", m: "All units held in this scheme across lots." },
  "nav": { s: "Net Asset Value (Price per MF Unit)", b: "MF equivalent of Share Price", m: "Latest per-unit price of the mutual fund declared by AMFI." },
  "loss": { s: "Unrealized Capital Loss", b: "0 tax + offsets other capital gains!", m: "Paper loss that lets you exit Regular MFs immediately without tax and reduce tax on profitable sales." },
  "switch units": { s: "Exact Units to Redeem/Switch Now", b: "Sized to stay within Rs. 1.25L tax-free LTCG", m: "Exact FIFO (>12-month) units to switch from ICICI Regular without crossing your annual tax-exempt LTCG limit." },
  "switch amt": { s: "Rupee Value Switching This FY", b: "Reinvest same amount in Direct Coin", m: "Approximate rupee value of Switch Units moving out of Regular into Direct." },
  "est. ltcg": { s: "Estimated Long-Term Capital Gain", b: "Tax-free up to Rs. 1.25L/FY per PAN", m: "Projected taxable long-term profit realized if you execute this switch." },
  "total p&l": { s: "Total Profit or Loss", b: "Green = Gain · Red = Loss", m: "Overall gain or loss since purchase." },
  "total gain": { s: "Total Capital Gain", b: "Taxed at slab rate for Debt", m: "Accumulated gain above cost basis." },
  "tax impact": { s: "How Redemption Gains Are Taxed", b: "Debt = Margin slab (e.g. 30%) · Eq LTCG = 0% up to 1.25L", m: "Shows whether switching triggers income-tax slab rates (Debt) vs equity LTCG exemption." },
  "scheme & class": { s: "Direct MF Name & Category", b: "Held on Coin at 0% commission", m: "Scheme name, broker badge, and Equity/Hybrid/Debt classification." },
  "commission": { s: "Distributor Trail Fee %", b: "Direct = 0% · Regular = ~0.9%/yr lost", m: "Confirms zero distributor trail commission is leaking out of this holding." },
  "status & execute": { s: "Clear Action Badge & Broker Trigger", b: "Follow badge action then click button", m: "Shows whether to Exit Now, Part-Switch, Hold, or Continue SIP, plus ICICI Direct / Zerodha Coin buttons." },
  "status & execute (varsity call)": { s: "Risk-Adjusted Verdict & Next Step", b: "Link jumps to exact B.1–B.4 execution row", m: "Summarizes Varsity peer quality verdict alongside the matching Tax/Switch or Coin SIP action." },
  "plan": { s: "Direct vs Regular Plan", b: "Always prefer Direct", m: "Direct plans go straight to the AMC (lower TER); Regular plans deduct ~0.9%/yr commission for distributors." },
  "3y roll (min)": { s: "3-Year Rolling Return Median (Worst Case)", b: "Higher median & higher Min = more consistent", m: "Measures median 3-year CAGR across every daily window (and worst 3-year period Min) — removes lucky end-date bias." },
  "5y roll": { s: "5-Year Rolling Return Median", b: "Long-term consistency vs Nifty 50", m: "Median 5-year annualized return across all historical rolling windows." },
  "sd %": { s: "Standard Deviation (Volatility %)", b: "Lower SD = smoother ride", m: "Measures how wildly fund returns swing around their average (risk/bumpy ride)." },
  "sharpe": { s: "Sharpe Ratio (Return per Unit Total Risk)", b: ">= 0.8 Strong · 0.5–0.8 Decent · < 0.3 Weak", m: "Extra return earned above a risk-free FD per unit of total volatility. Higher is better." },
  "sortino": { s: "Sortino Ratio (Return per Unit Downside Risk)", b: ">= 1.1 Strong · Penalizes only crashes", m: "Like Sharpe, but ignores upside spikes and only penalizes harmful downside drops. Higher is better." },
  "up / down": { s: "Up-Capture % / Down-Capture % vs Nifty 50", b: "Ideal: Up > 100%, Down < 95%", m: "Shows % of Nifty rally captured in bull months vs % of Nifty crash suffered in bear months." },
  "diff / te": { s: "Tracking Difference / Tracking Error", b: "Closer to 0% / <0.5% TE = cleaner Index tracking", m: "For Index funds: Diff is annual return gap vs Nifty 50 benchmark; TE is daily replication wobble." },
  "suggested sip": { s: "Recommended Monthly SIP", b: "Funded within your monthly surplus", m: "How much of your monthly surplus is assigned to this goal." },
  "required sip": { s: "Ideal Monthly SIP Needed for 100% Goal", b: "Compare with Suggested SIP", m: "Monthly SIP math says you need to hit the full future goal cost on time." },
  "target fund & coin action": { s: "Recommended Direct MF & SIP Button", b: "Automate on Zerodha Coin", m: "Direct plan scheme suited to this goal's timeline plus 1-click Coin action." },
  "target funds / etfs, current price & est. qty/mo": { s: "Exact Monthly Funds/ETFs, Today's NAV/LTP & Units/Shares", b: "Zero commission Direct MFs + Liquid Core ETFs", m: "Splits Suggested SIP across concrete Direct MFs & Core ETFs using current-date NAV/LTP to show estimated units/shares per month." },
  "instrument & broker": { s: "Stock / Mutual Fund / ETF & Broker Account", b: "Keep Equity Core in Direct Coin/Kite", m: "Exact holding name, asset type (Stock SIP vs Direct/Regular MF vs Core ETF), and execution platform." },
  "goals served": { s: "Financial Goals Funded by This SIP", b: "Higher-priority goals fund first", m: "Lists which family/retirement goals receive each monthly installment." },
  "current nav / ltp": { s: "Latest Mutual Fund NAV or Stock/ETF Price Today", b: "Used to compute Est. Qty / Month", m: "Most recent market NAV (MFs) or Last Traded Price (Stocks/ETFs) as of today's snapshot date." },
  "est. qty / month": { s: "Estimated Monthly Units or Shares to Buy", b: "Target Amount / Current NAV or LTP", m: "Approximate mutual fund units (u/mo) or ETF shares (sh/mo) each monthly SIP buys at current prices." },
  "exact cost": { s: "Exact Rupee Outflow (Qty × Current Price)", b: "Matches Monthly 1L or Stock Exit Budget", m: "Actual rupee spend using integer ETF shares or MF SIP rupees at today's NAV/LTP so total stays within budget." },
  "existing corpus": { s: "Savings Already Assigned to This Goal", b: "Reduces remaining monthly SIP burden", m: "Existing corpus currently earmarked toward this future milestone." },
  "one-time boost": { s: "Lumpsum Seed Added From Stock Exits", b: "Zero extra cash beyond SELL/TRIM proceeds", m: "Portion of Stock Exit proceeds deployed as a one-time buy into this goal." },
  "new corpus": { s: "Goal Corpus Immediately After One-Time Buy", b: "Existing Corpus + One-Time Boost", m: "Updated starting base that compounds toward the target year alongside Monthly SIPs." },
  "est. monthly outlay": { s: "Current Monthly Spend / Held Value", b: "Redirect stopped/paused SIPs to C.1", m: "Estimated monthly rupee outflow based on ICICI ledger buy cadence (for Stock SIPs) or current value (for MFs)." },
  "monthly action & rationale": { s: "Continue vs Pause vs Stop Monthly SIP", b: "Never average down weak/declining stocks", m: "Shows whether to keep adding monthly, pause during elevated P/E, or stop and reallocate into C.1 Direct MFs/ETFs." },
  "regular fund to exit": { s: "High-Fee / Thematic Regular MF to Replace", b: "Regular charges ~0.9%/yr hidden trail commission", m: "Existing ICICI Regular Large-Cap, Gold FoF, or Thematic MF earmarked to switch into low-TER Direct Index or Gold ETF." },
  "timing & broker": { s: "Exact Window to Execute Switch", b: "Now (0 Tax / FY LTCG) vs Apr 1 Reset", m: "Tells whether to execute right now within tax-free LTCG / loss offset, or wait until April 1 reset while stopping new SIPs." },
  "switch qty & amt": { s: "Units & Rupees Eligible to Move", b: "Matches B.1 / B.2 tax-free units", m: "Exact Regular MF units and rupee amount ready for tax-efficient switching." },
  "target direct index / etf & est. qty": { s: "Recommended Low-Cost Passive Replacement", b: "Zero commission Index MF or Liquid ETF", m: "Target Nifty 50 / Nifty 500 Direct Index MF or GOLDBEES ETF plus estimated units/shares at live NAV/LTP." },
  "principal (keep safe vs move)": { s: "Protected Buffer vs Moveable Excess (Rs.)", b: "Keep Emergency Floor untouched; move only excess", m: "Splits total balance into safeguarded emergency/low-slab rupees vs actionable excess eligible for higher post-tax yield." },
  "maturity & auto-renew": { s: "FD Maturity Date & Auto-Renew Flag", b: "Disable Auto-Renew before maturity", m: "Shows days left to maturity so you never incur premature withdrawal penalty, and flags auto-renewals to turn off." },
  "clear-cut verdict, safeguards & execute": { s: "FD vs MF Decision & Safety Checks", b: "Keep 0%-slab FDs; Move 30%-slab excess to Arbitrage/Loan", m: "States clearly whether to keep FD or move to Direct Arbitrage MF / prepay loan, plus DICGC Rs. 5L & Auto-Renew safeguards." },
  "demat etf": { s: "Exchange-Traded Fund Held in Demat", b: "Traded live on NSE like a stock", m: "Passive index or gold/silver ETF held in your ICICI/Zerodha demat account (with broker code if different)." },
  "broker / account": { s: "Where Units Are Held (ICICI vs Zerodha & PAN)", b: "Tells which login/account to place orders in", m: "Shows ICICI Direct (Self PAN) vs Zerodha (Self/Spouse PAN) and unit count so you execute in the right broker." },
  "ltp": { s: "Last Traded Price (Market Price Now)", b: "Compare LTP against NSE iNAV before buying", m: "Current live price on NSE. Never place a Market order on thin ETFs." },
  "nse inav": { s: "Indicative Net Asset Value (Fair Value)", b: "True underlying basket value", m: "Real-time fair value of 1 ETF unit computed by NSE from underlying shares/gold. Buy via Limit order near iNAV." },
  "prem / disc": { s: "Premium (+) or Discount (-) vs iNAV", b: "Safe: within -0.5% to +0.75% · Avoid > +2%", m: "How much more (+) or less (-) the market price charges compared to fair iNAV. Positive means overpaying." },
  "bid-ask spread": { s: "Gap Between Best Buyer & Best Seller Price", b: "<= 0.50% = Liquid · > 0.50% = Wide/Illiquid", m: "Hidden execution cost when buying/selling ETFs. Wide spreads mean Prefer Direct Index MFs instead." },
  "execution guidance": { s: "ETF Liquidity Verdict & NSE Link", b: "Always use Limit Orders near iNAV", m: "Checks turnover and spread to confirm if the ETF is liquid enough to trade or if Direct MF is safer." },
  "fd & holder": { s: "Fixed Deposit ID, Bank & Holder Tax Slab", b: "FD interest is taxed yearly at slab %", m: "Identifies bank, family holder, and marginal tax slab (e.g. 30% Self vs 0% Spouse)." },
  "fd gross / net": { s: "Before-Tax vs After-Tax FD Return", b: "7% FD at 30% slab nets only ~4.9%!", m: "Shows promised headline FD rate vs actual return left in your pocket after income tax." },
  "direct arbitrage mf (net)": { s: "After-Tax Return of Direct Arbitrage MF", b: "Equity-taxed: ~6.1–7.0% net (beats 30% slab FD)", m: "Safe equity-taxed alternative to FDs: gains taxed only at exit via LTCG (0% within Rs. 1.25L/yr or 12.5%) instead of 30% yearly." },
  "maturity": { s: "FD Maturity Date & Days Left", b: "Wait until maturity to avoid penalty", m: "Days until FD matures cleanly without premature withdrawal charges; disable auto-renew on FDs marked SHIFT." },
  "signals": { s: "Screener + NSE Screening Pills", b: "Click any pill for threshold details", m: "Snapshot of Valuation, Institutional flows, ROCE, Sales, Cash Flow, and 200-DMA trend." },
  "quantitative ips scorecard & timestamped ai verification": { s: "0–100 Scorecard + AI Filing Audit", b: "Quant score resolves mixed AI prose", m: "Top card scores Quality, Trajectory, Valuation & Coverage (0–100); expandable box below holds quarterly trends & NSE filings from AI." },
  "evaluated action & broker execute": { s: "Final Call, Tax Lots & Approval Log", b: "Approve / Execute / Re-validate", m: "Shows account holding details, recommended order qty, Kite/ICICI buttons, and human approval tracking." },
  "recommended etf & role": { s: "Suggested Liquid Core / Cash ETF", b: "Low fee, high NSE liquidity", m: "Broad index or liquid 1D-rate ETF used to redeploy cash cleanly without single-stock risk." },
  "ltp & inav prem": { s: "Live Price vs Fair Value Check", b: "Place Limit order near iNAV", m: "Current price vs NSE iNAV so you never overpay on ETF spreads." },
  "nse turnover": { s: "Daily Trading Volume on NSE (Rs. Cr/day)", b: ">= Rs. 10 Cr/day = High liquidity", m: "Higher daily rupee volume ensures tight bid-ask spreads and easy exits." },
  "target amount": { s: "Planned Rupee Allocation", b: "Portfolio proceeds × Alloc %", m: "Suggested rupee amount to deploy into this ETF after executing SELLs/TRIMs." },
  "limit buy on zerodha": { s: "Calculated Share Qty & Kite Limit Order", b: "Always verify iNAV & place Limit order", m: "Exact ETF units affordable within Target Amount plus 1-click Kite buy button." },
  "symbol & thesis": { s: "Candidate Stock & Your Buying Thesis", b: "Write why you want to own it", m: "Watchlist ticker, company details (hover for ISIN), and your original investment reason." },
  "price & target": { s: "Current Market Price vs Target Buy Price", b: "Positive % = Margin of Safety below target", m: "Compares today's CMP against the price you want to pay." },
  "held & 8% cap": { s: "Current Position & IPS Single-Stock Limit", b: "IPS Rule: <= 8% of net worth per stock", m: "Shows existing shares held and how much room remains before hitting the 8% single-stock cap." },
  "opportunity call": { s: "BUY / WATCH / AVOID Decision (0–100)", b: ">= 68 + Cap Room = BUY Ready", m: "Shows whether the candidate passes the IPS score, Target Price, 8% concentration cap, and 15–20 stock cap. Click to explain score." },
  "3-axis ips breakdown": { s: "Quality · Trajectory · Valuation · Coverage", b: "Click any pill or 'What these scores mean ⓘ'", m: "Splits the 0–100 IPS score into Business Quality (70%), Trajectory & Flows (15%), and Valuation (15%). Click to inspect weights." },
  "actions": { s: "Order Execution, AI Audit & Watchlist Controls", b: "Run AI Audit before large buys", m: "Kite buy/replace tickets, AI 1.3.D verification check, or remove from watchlist." }
};

function _lookupColGlossary(cleanLabel) {
  const k = String(cleanLabel || '').replace(/[ⓘ↘↗▾?]/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
  if (_COL_GLOSSARY[k]) return _COL_GLOSSARY[k];
  if (k.includes('p&l') || k.includes('profit')) return _COL_GLOSSARY["profit (p&l)"];
  if (k.includes('sharpe')) return _COL_GLOSSARY["sharpe"];
  if (k.includes('sortino')) return _COL_GLOSSARY["sortino"];
  if (k.includes('inav')) return _COL_GLOSSARY["nse inav"];
  if (k.includes('broker')) return _COL_GLOSSARY["broker / account"];
  if (k.includes('tax')) return _COL_GLOSSARY["tax bucket"];
  if (k.includes('ltcg')) return _COL_GLOSSARY["est. ltcg"];
  if (k.includes('sip')) return _COL_GLOSSARY["allocated sip"];
  if (k.includes('verdict')) return _COL_GLOSSARY["verdict"];
  if (k.includes('signal')) return _COL_GLOSSARY["signals"];
  if (k.includes('action') || k.includes('execute')) return _COL_GLOSSARY["status & execute"];
  return null;
}

function explainColumnHelp(label, info) {
  const modal = document.getElementById('sig-modal');
  const titleEl = document.getElementById('sig-modal-title');
  const bodyEl = document.getElementById('sig-modal-body');
  if (!modal || !titleEl || !bodyEl || !info) return;
  titleEl.textContent = 'Column Guide · ' + label;
  bodyEl.innerHTML =
    `<div class="sig-explain-box focused"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><strong>${_escHtml(info.s)}</strong><span class="badge badge-invest">Plain English</span></div>` +
    `<div style="font-size:13px;color:#1e293b;margin-top:6px">${_escHtml(info.m)}</div></div>` +
    `<div class="sig-explain-box"><strong>Good Benchmark / What to Look For</strong><div style="font-size:12.5px;color:#334155;margin-top:4px">${_escHtml(info.b)}</div></div>`;
  modal.classList.add('open');
}

function hydrateColumnTooltips(root = document) {
  (root || document).querySelectorAll('table th').forEach(th => {
    if (th.dataset.tipDone === '1') return;
    const rawTxt = (th.textContent || '').replace(/\s+/g, ' ').trim();
    if (!rawTxt) return;
    const info = _lookupColGlossary(rawTxt);
    if (!info) return;
    th.dataset.tipDone = '1';
    const cleanName = rawTxt.replace(/[ⓘ↘↗▾?]/g, '').replace(/\s+/g, ' ').trim();
    const tipStr = `${info.s}: ${info.m} (Tip: ${info.b})`;
    th.title = tipStr;
    th.classList.add('th-has-tip');
    const hasInnerBtn = Boolean(th.querySelector('button, a, input, select'));
    const hBtn = document.createElement('button');
    hBtn.type = 'button';
    hBtn.className = 'th-help-btn';
    hBtn.title = tipStr;
    hBtn.setAttribute('aria-label', 'Explain column ' + cleanName);
    hBtn.textContent = '?';
    hBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      ev.preventDefault();
      explainColumnHelp(cleanName, info);
    });
    th.appendChild(hBtn);
    if (!hasInnerBtn) {
      th.addEventListener('click', (ev) => {
        if (ev.target && ev.target.closest('.th-help-btn')) return;
        explainColumnHelp(cleanName, info);
      });
    }
  });
}

function hydrateMobileTables(root = document) {
  (root || document).querySelectorAll('.table-wrap table').forEach(tbl => {
    const ths = Array.from(tbl.querySelectorAll('thead tr:first-child th'));
    if (!ths.length) return;
    const labels = ths.map(th => (th.textContent || '').replace(/\s+/g, ' ').trim());
    tbl.classList.add('mob-cards');
    tbl.querySelectorAll('tbody tr').forEach(tr => {
      const tds = Array.from(tr.children).filter(el => el.tagName === 'TD');
      tds.forEach((td, idx) => {
        if (td.hasAttribute('colspan')) return;
        const lbl = labels[idx] || '';
        if (lbl && !td.dataset.label) td.dataset.label = lbl;
        if (idx > 0 && !td.classList.contains('mob-block')) {
          const isRich = Boolean(
            td.querySelector('.sig-pills, .sig-explain-box, .kpi-card, .action-btns, input, select, textarea, .alloc-bar-bg')
            || td.classList.contains('sig')
            || ((td.textContent || '').trim().length > 48)
          );
          if (isRich) td.classList.add('mob-block');
        }
      });
    });
  });
}

document.addEventListener('DOMContentLoaded', () => {
  hydrateMobileTables(document);
  hydrateColumnTooltips(document);
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSignalModal(); });
"""


def render_login_page(next_url: str = "/", auth_enabled: bool = True) -> str:
    """Standalone login page protecting the Web Dashboard."""
    safe_next = next_url if (next_url.startswith("/") and not next_url.startswith("//")) else "/"
    info_note = (
        ""
        if auth_enabled else
        '<div class="alert-item alert-warn" style="margin-bottom:14px">Login is not currently enabled. Go to <a href="/settings#web-auth-security">Settings &rarr; Web Login &amp; Security</a> to set a username and password.</div>'
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Sign In · Portfolio Advisor</title>
  <style>{_BASE_CSS}</style>
</head>
<body style="display:flex;align-items:center;justify-content:center;min-height:100vh;padding:16px">
  <div class="card" style="max-width:410px;width:100%;padding:24px;margin:0">
    <div style="margin-bottom:16px">
      <div style="font-size:12px;font-weight:700;color:var(--accent);text-transform:uppercase;letter-spacing:0.05em">Portfolio &amp; Goal Advisor</div>
      <h1 style="margin:4px 0 6px;font-size:21px">Sign In</h1>
      <p class="card-sub" style="margin:0">Enter your local dashboard credentials to unlock holdings, tax switches, and broker actions.</p>
    </div>
    {info_note}
    <div id="login-err" class="alert-item alert-bad" style="display:none;margin-bottom:12px"></div>
    <form onsubmit="return submitLogin(event)">
      <input type="hidden" id="login-next" value="{_e(safe_next)}">
      <div style="margin-bottom:12px">
        <label class="muted" style="display:block;font-weight:600;margin-bottom:4px">Username</label>
        <input id="login-user" class="input-sm" style="width:100%;padding:9px 11px;font-size:14px" autocomplete="username" value="admin" required>
      </div>
      <div style="margin-bottom:16px">
        <label class="muted" style="display:block;font-weight:600;margin-bottom:4px">Password</label>
        <input id="login-pass" type="password" class="input-sm" style="width:100%;padding:9px 11px;font-size:14px" autocomplete="current-password" placeholder="Enter password" required autofocus>
      </div>
      <button id="login-btn" type="submit" class="btn btn-primary" style="width:100%;justify-content:center;padding:10px;font-size:14px">Sign In</button>
    </form>
  </div>
  <script>
    async function submitLogin(ev) {{
      ev.preventDefault();
      const btn = document.getElementById('login-btn');
      const errEl = document.getElementById('login-err');
      if (errEl) errEl.style.display = 'none';
      if (btn) {{ btn.disabled = true; btn.textContent = 'Signing in...'; }}
      try {{
        const res = await fetch('/api/login', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{
            username: document.getElementById('login-user')?.value || '',
            password: document.getElementById('login-pass')?.value || '',
            next: document.getElementById('login-next')?.value || '/',
          }}),
        }});
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Login failed');
        window.location.href = out.next || '/';
      }} catch (err) {{
        if (errEl) {{ errEl.textContent = err.message; errEl.style.display = 'block'; }}
        if (btn) {{ btn.disabled = false; btn.textContent = 'Sign In'; }}
      }}
      return false;
    }}
  </script>
</body>
</html>"""


def _render_shell(title: str, active_nav: str, ref_date: str, body_html: str, extra_js: str = "", auth_enabled: bool = False) -> str:
    nav_items = [
        ("overview", "/", "1. Overview & Goals"),
        ("stocks", "/stocks", "2. Stocks & ETFs"),
        ("mf", "/mutual-funds", "3. Mutual Funds & Tax"),
        ("ai", "/ai-audit", "4. AI Exit Audit (1.3.D)"),
        ("opportunities", "/opportunities", "6. Opportunities"),
        ("sip", "/sip-plan", "7. SIP & Kids Goal Plan"),
        ("settings", "/settings", "5. Profile & Goals Setup"),
    ]
    nav_html = "".join(
        f'<a href="{href}" class="{"active" if key == active_nav else ""}">{_e(label)}</a>'
        for key, href, label in nav_items
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_e(title)} · Portfolio Advisor</title>
  <style>{_BASE_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <span>Portfolio &amp; Goal Advisor</span>
        <span class="brand-pill">{_e(ref_date)}</span>
      </div>
      <nav class="nav">{nav_html}</nav>
      <div class="topbar-actions">
        <button id="btn-refresh-live" type="button" class="btn btn-primary" onclick="refreshLiveMarket()">
          Refresh Live Prices &amp; YoY
        </button>
        {('<a href="/logout" class="btn btn-dark" title="Sign out of Web UI">Sign Out</a>' if auth_enabled else '')}
      </div>
    </div>
  </header>
  <main class="container">
    {body_html}
  </main>
  <div id="toast" class="toast" role="status" aria-live="polite"></div>
  <div id="sig-modal" class="modal-backdrop" onclick="if (event.target === this) closeSignalModal()">
    <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="sig-modal-title">
      <div class="modal-head">
        <strong id="sig-modal-title">Signal Breakdown</strong>
        <button type="button" class="btn-xs btn-copy" onclick="closeSignalModal()">Close ×</button>
      </div>
      <div id="sig-modal-body" class="modal-body"></div>
    </div>
  </div>
  <script>{_COMMON_JS}\n{extra_js}</script>
</body>
</html>"""


def render_overview_page(data: dict) -> str:
    """Page 1: Consolidated Net Worth, Inbox Uploader, Alerts, Allocation & Goal SIPs."""
    s = data["summary"]
    inbox_files = data.get("inbox_files", [])

    # Inbox files strip
    inbox_rows = "".join(
        f'<tr><td><strong>{_e(f["name"])}</strong></td>'
        f'<td>{_e(f["kind"])}</td>'
        f'<td class="num">{f["size_kb"]:.1f} KB</td>'
        f'<td class="muted">{_e(f["modified"])}</td></tr>'
        for f in inbox_files
    ) or '<tr><td colspan="4" class="muted">No files found in data/inbox/. Upload CSV/XLS/XLSX exports above.</td></tr>'

    # Broker split cards inside Net Worth
    broker_rows = "".join(
        f'<tr><td>&nbsp;&nbsp;↳ {_e(b["broker"])}</td>'
        f'<td class="num"><strong>{_inr(b["val"])}</strong></td>'
        f'<td>{_e(b["tax_bucket"])} ({b["positions"]} pos · P&amp;L <span class="{"pos" if b["pnl"] >= 0 else "neg"}">{_inr(b["pnl"], True)}</span>)</td></tr>'
        for b in s["broker_breakdown"]
    )

    palette = [
        "#2563eb", "#059669", "#d97706", "#7c3aed", "#0891b2",
        "#dc2626", "#4f46e5", "#65a30d", "#ea580c", "#475569",
    ]

    def _segment_href(bucket: str) -> str:
        b = bucket.lower()
        if "direct equity" in b:
            return "/stocks"
        if "mf" in b or "etf" in b or "index" in b or "gold" in b:
            return "/mutual-funds"
        if "deposit" in b or "cash" in b or "epf" in b or "bond" in b:
            return "#fd-other-card"
        if "land" in b or "property" in b:
            return "/settings"
        return "#net-worth-split"

    alloc_items = [a for a in (s.get("asset_allocation") or []) if float(a.get("val") or 0) > 0]
    tot_alloc = sum(float(a.get("val") or 0) for a in alloc_items) or 1.0
    cx, cy, r_out, r_in = 120.0, 120.0, 96.0, 56.0
    pie_paths = []
    start_ang = -math.pi / 2.0

    for idx, a in enumerate(alloc_items):
        color = palette[idx % len(palette)]
        val_a = float(a.get("val") or 0.0)
        pct_a = float(a.get("pct") or (val_a / tot_alloc * 100.0))
        href = _segment_href(str(a["bucket"]))
        val_lbl = _inr(val_a)
        sweep = (val_a / tot_alloc) * (2.0 * math.pi)

        if len(alloc_items) == 1 or sweep >= 2.0 * math.pi - 1e-4:
            d = (
                f"M {cx} {cy - r_out:.2f} "
                f"A {r_out} {r_out} 0 1 1 {cx - 0.01:.2f} {cy - r_out:.2f} Z "
                f"M {cx} {cy - r_in:.2f} "
                f"A {r_in} {r_in} 0 1 0 {cx - 0.01:.2f} {cy - r_in:.2f} Z"
            )
            fill_rule = ' fill-rule="evenodd"'
        else:
            end_ang = start_ang + sweep
            x1_o, y1_o = cx + r_out * math.cos(start_ang), cy + r_out * math.sin(start_ang)
            x2_o, y2_o = cx + r_out * math.cos(end_ang), cy + r_out * math.sin(end_ang)
            x1_i, y1_i = cx + r_in * math.cos(end_ang), cy + r_in * math.sin(end_ang)
            x2_i, y2_i = cx + r_in * math.cos(start_ang), cy + r_in * math.sin(start_ang)
            large = 1 if sweep > math.pi else 0
            d = (
                f"M {x1_o:.2f} {y1_o:.2f} "
                f"A {r_out} {r_out} 0 {large} 1 {x2_o:.2f} {y2_o:.2f} "
                f"L {x1_i:.2f} {y1_i:.2f} "
                f"A {r_in} {r_in} 0 {large} 0 {x2_i:.2f} {y2_i:.2f} Z"
            )
            fill_rule = ""
            start_ang = end_ang

        pie_paths.append(
            f'<path class="pie-slice" data-idx="{idx}" data-label="{_e(a["bucket"])}" '
            f'data-val="{_e(val_lbl)}" data-pct="{pct_a:.1f}%" data-href="{_e(href)}" '
            f'd="{d}"{fill_rule} fill="{color}" stroke="#ffffff" stroke-width="1.8" '
            f'onmouseenter="focusPieSlice({idx})" onclick="openPieSegment({idx})">'
            f'<title>{_e(a["bucket"])}: {_e(val_lbl)} ({pct_a:.1f}%)</title></path>'
        )

    if not pie_paths:
        pie_paths.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r_out}" fill="#e2e8f0" />'
            f'<circle cx="{cx}" cy="{cy}" r="{r_in}" fill="#ffffff" />'
        )

    top_seg = alloc_items[0] if alloc_items else {"bucket": "Investable", "val": s["investable_net_worth"], "pct": 100.0}
    pie_svg_html = (
        f'<div class="pie-box">'
        f'<svg id="alloc-pie-svg" class="pie-svg" viewBox="0 0 240 240" role="img" aria-label="Asset allocation pie chart">'
        f'{"".join(pie_paths)}'
        f'<text id="pie-center-pct" x="120" y="114" text-anchor="middle" font-size="20" font-weight="700" fill="#0f172a">{float(top_seg.get("pct") or 0):.1f}%</text>'
        f'<text id="pie-center-lbl" x="120" y="133" text-anchor="middle" font-size="10.5" font-weight="600" fill="#475569">{_e(str(top_seg.get("bucket", ""))[:18])}</text>'
        f'<text id="pie-center-val" x="120" y="148" text-anchor="middle" font-size="10" fill="#64748b">{_e(_inr(float(top_seg.get("val") or 0)))}</text>'
        f'</svg>'
        f'<div class="muted" style="margin-top:6px;font-size:11.5px">Hover or tap any slice / row to inspect or open segment</div>'
        f'</div>'
    )

    alloc_rows_list = []
    for idx, a in enumerate(alloc_items):
        color = palette[idx % len(palette)]
        href = _segment_href(str(a["bucket"]))
        alloc_rows_list.append(
            f'<tr class="alloc-row" data-idx="{idx}" data-href="{_e(href)}" '
            f'onmouseenter="focusPieSlice({idx})" onclick="openPieSegment({idx})">'
            f'<td><span class="alloc-dot" style="background:{color}"></span><strong>{_e(a["bucket"])}</strong> <span class="muted">↗</span></td>'
            f'<td class="num">{_inr(a["val"])}</td>'
            f'<td class="num" style="width:130px">'
            f'<div>{a["pct"]:.1f}%</div>'
            f'<div class="alloc-bar-bg"><div class="alloc-bar-fill" style="width:{min(100.0, a["pct"]):.1f}%;background:{color}"></div></div>'
            f'</td></tr>'
        )
    alloc_rows = "".join(alloc_rows_list) or '<tr><td colspan="3" class="muted">No investable segments loaded.</td></tr>'
    seg_details = s.get("segment_details") or {}
    seg_details_json = _json_script_safe(seg_details)
    init_seg_name = str(top_seg.get("bucket") or "Direct Equity")
    init_seg_items = seg_details.get(init_seg_name) or []
    init_seg_rows_list = []
    for it in init_seg_items:
        ak = str(it.get("action_kind") or "HOLD")
        badge_act = "INVEST" if ak == "BUY" else ak
        pnl_cls = "pos" if float(it.get("pnl") or 0) >= 0 else "neg"
        q_str = f"{it['qty']:,.3f}".rstrip("0").rstrip(".") if isinstance(it.get("qty"), float) else str(it.get("qty", 1))
        isin_s = str(it.get("isin") or "").strip()
        isin_attr = f' class="has-isin" data-isin="{_e(isin_s)}" title="ISIN: {_e(isin_s)}"' if isin_s else ""
        init_seg_rows_list.append(
            f'<tr style="cursor:pointer" onclick="window.location.href=\'{_e(it["href"])}\'">'
            f'<td><strong{isin_attr}>{_e(it["name"])}</strong><div class="muted">{_e(it["sub"])}</div></td>'
            f'<td class="num">{_e(q_str)}<div class="muted">Buy Rs. {float(it["avg_price"]):,.1f} / Cur {float(it["ltp"]):,.1f}</div></td>'
            f'<td class="num">{_inr(it["invested"])}</td>'
            f'<td class="num"><strong>{_inr(it["val"])}</strong></td>'
            f'<td class="num {pnl_cls}">{_inr(it["pnl"], True)}<div class="muted">({float(it["pnl_pct"]):+.1f}%)</div></td>'
            f'<td><a href="{_e(it["href"])}" style="text-decoration:none" onclick="event.stopPropagation()">{_badge_for_action(badge_act, it["rec"])}</a></td>'
            f'</tr>'
        )
    init_seg_rows_html = "".join(init_seg_rows_list) or '<tr><td colspan="6" class="muted">No items in this segment.</td></tr>'
    init_seg_href = _segment_href(init_seg_name)

    def _alert_class(txt: str) -> str:
        u = txt.upper()
        if "MATURITY" in u or "ILLIQUIDITY" in u or "CONCENTRATION" in u:
            return "alert-crit"
        if "IDLE" in u or "COMMISSION" in u or "REBALANCE" in u or "GAP" in u:
            return "alert-warn"
        if "NORMAL" in u:
            return "alert-ok"
        return ""

    alerts_html = "".join(
        f'<div class="alert-item {_alert_class(a)}">{_e(a)}</div>'
        for a in s["alerts"]
    )

    goal_rows = "".join(
        f'<tr>'
        f'<td><strong>{_e(r["label"])}</strong><div class="muted">{_e(r["target_year"])} ({r["yrs"]:.0f} yrs left)</div></td>'
        f'<td>{_badge_for_action("HOLD" if "Funded" in r["status"] else "TRIM", r["status"])}</td>'
        f'<td class="num"><strong>{_inr(r["alloc_sip"])}/mo</strong></td>'
        f'<td class="num">{_inr(r["req_sip"])}/mo</td>'
        f'<td>{_e(r["mix_label"])}</td>'
        f'</tr>'
        for r in s["allocations"]
    )

    h = s["hygiene"] or {}
    ys = s["yearly_summary"] or {}
    eq_diff = s["actual_eq_pct"] - s["target_eq_pct"]
    eq_note = f"+{eq_diff:.1f}% overweight" if eq_diff > 0 else f"{eq_diff:.1f}% vs target"

    gap_banner = ""
    if s["total_req_sip"] > s["surplus"]:
        gap_banner = (
            f'<div class="alert-item alert-warn" style="margin-bottom:12px">'
            f'<strong>Funding Gap Alert:</strong> Required SIP ({_inr(s["total_req_sip"])}/mo) exceeds '
            f'monthly surplus ({_inr(s["surplus"])}/mo) by <strong>{_inr(s["total_req_sip"] - s["surplus"])}/mo</strong>. Prioritized by goal rank.'
            f'</div>'
        )

    fd_cmp = s.get("fd_vs_mf") or {}
    fd_cmp_by_id = {x["fd_id"]: x for x in (fd_cmp.get("rows") or [])}
    fd_rows_list = []
    for r in s.get("fds_rows", []):
        fc = fd_cmp_by_id.get(r["fd_id"], {})
        post_pct = fc.get("post_tax_pct")
        rec_txt = fc.get("recommendation") or r["purpose"]
        rec_kind = fc.get("rec_kind", "KEEP")
        badge_act = "SELL" if rec_kind in ("PREPAY", "SHIFT") else "HOLD"
        net_html = f'<div class="muted">Net {post_pct:.2f}%</div>' if post_pct is not None else ""
        fd_rows_list.append(
            f'<tr><td><strong>{_e(r["fd_id"])}</strong></td><td>{_e(r["holder"])}</td><td>FD ({_e(r["bank"])})</td>'
            f'<td class="num">{_inr(r["principal"])}</td>'
            f'<td class="num">{r["interest_rate"]:.2f}%{net_html}</td>'
            f'<td>{_e(r["maturity_date"])}</td>'
            f'<td>{_badge_for_action(badge_act, rec_txt)}<div class="muted">{_e(fc.get("rationale") or r["purpose"])}</div></td></tr>'
        )
    fd_rows_html = "".join(fd_rows_list)
    oi_rows_html = "".join(
        f'<tr><td><strong>{_e(r["investment_id"] or r["category"])}</strong></td><td>{_e(r["holder"])}</td>'
        f'<td>{_e(r["category"])} · {_e(r["name"])}</td>'
        f'<td class="num">{_inr(r["current_value"])}</td><td class="num">{r["interest_rate"]:.2f}%</td>'
        f'<td>{_e(r["maturity_date"] or "-")}</td><td class="muted">{_e(r["notes"])}</td></tr>'
        for r in s.get("other_investments_rows", [])
    )
    fd_other_card = ""
    if fd_rows_html or oi_rows_html:
        fd_other_card = f"""
        <section id="fd-other-card" class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Fixed Deposits &amp; Other Non-Broker Investments (Self / Spouse / Kids)</h2>
              <p class="card-sub">Loaded from <code>fixed_deposits.csv</code> and <code>other_investments.csv</code> in <code>data/inbox/</code></p>
            </div>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>ID</th><th>Holder PAN</th><th>Instrument</th><th class="num">Amount / Value</th><th class="num">Rate %</th><th>Maturity</th><th>Notes / Purpose</th></tr></thead>
              <tbody>{fd_rows_html}{oi_rows_html}</tbody>
            </table>
          </div>
        </section>
        """

    ledger_card = ""
    if s.get("ledger_summary"):
        ls = s["ledger_summary"]
        sip_chips = ", ".join(ls.get("sip_stocks", [])) or "None"
        charges_tot = float(ls.get("total_txn_charges", 0.0)) + float(ls.get("total_stamp_duty", 0.0))
        ledger_card = f"""
        <section class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">ICICI Direct Equity Transaction Ledger &amp; FIFO Tax Audit</h2>
              <p class="card-sub">{ls.get('total_txns', 0)} trades ({ls.get('buy_txns', 0)} Buys / {ls.get('sell_txns', 0)} Sells · {_e(ls.get('min_date', ''))} to {_e(ls.get('max_date', ''))} · {ls.get('matched_holdings', 0)} matched open holdings)</p>
            </div>
          </div>
          <div class="kpi-grid" style="margin-bottom:0">
            <div class="kpi-card">
              <div class="kpi-label">{_e(ls.get('fy_label', 'Current FY'))} Realized LTCG</div>
              <div class="kpi-val {'pos' if ls.get('fy_realized_ltcg', 0) >= 0 else 'neg'}">{_inr(ls.get('fy_realized_ltcg', 0), True)}</div>
              <div class="kpi-note">{ls.get('fy_sell_count', 0)} sell fills this FY</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">{_e(ls.get('fy_label', 'Current FY'))} Realized STCG</div>
              <div class="kpi-val {'pos' if ls.get('fy_realized_stcg', 0) >= 0 else 'neg'}">{_inr(ls.get('fy_realized_stcg', 0), True)}</div>
              <div class="kpi-note">FIFO holding &lt; 365 days</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Cumulative Brokerage</div>
              <div class="kpi-val">{_inr(ls.get('total_brokerage', 0))}</div>
              <div class="kpi-note">+{_inr(charges_tot)} charges &amp; stamp duty</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Active ICICI Stock SIPs</div>
              <div class="kpi-val">{len(ls.get('sip_stocks', []))}</div>
              <div class="kpi-note">{_e(sip_chips)}</div>
            </div>
          </div>
        </section>
        """

    st_bundle = data.get("stocks") or {}
    pre_exit_items = st_bundle.get("pre_exit_prompts") or []
    fc_sell = sum(1 for p in pre_exit_items if (p.get("quant_eval") or {}).get("action_kind") == "SELL")
    fc_trim = sum(1 for p in pre_exit_items if (p.get("quant_eval") or {}).get("action_kind") in ("TRIM", "VERIFY"))
    fc_hold = sum(1 for p in pre_exit_items if (p.get("quant_eval") or {}).get("action_kind") == "HOLD")
    full_exit_tile_num = fc_sell if pre_exit_items else (h.get('weak_exits', 0) + h.get('gain_prunes', 0))
    trim_tile_num = fc_trim if pre_exit_items else h.get('part_trims', 0)

    opp_bundle = data.get("opportunities") or {}
    st_buy_cnt = int(opp_bundle.get("buy_count") or 0)
    mf_bundle = data.get("mutual_funds") or {}
    mf_cnts = mf_bundle.get("mf_action_counts") or {}
    mf_buy_cnt = int(mf_cnts.get("BUY") or 0)
    mf_sell_cnt = int(mf_cnts.get("SELL") or 0)
    mf_trim_cnt = int(mf_cnts.get("TRIM") or 0)
    mf_hold_cnt = int(mf_cnts.get("HOLD") or 0)

    body_tiles_html = f"""
    <section class="kpi-grid">
      <a href="#net-worth-split" class="kpi-card kpi-tile">
        <div>
          <div class="tile-head"><span class="kpi-label">Investable Assets</span><span class="tile-arrow">Split ↘</span></div>
          <div class="kpi-val">{_inr(s['investable_net_worth'])}</div>
        </div>
        <div class="kpi-note">Broker ({_inr(s['broker_val'])}) + Cash/FD ({_inr(s['cash_total'])})</div>
      </a>
      <a href="/settings" class="kpi-card kpi-tile">
        <div>
          <div class="tile-head"><span class="kpi-label">Total Net Worth</span><span class="tile-arrow">Setup ↗</span></div>
          <div class="kpi-val">{_inr(s['total_net_worth'])}</div>
        </div>
        <div class="kpi-note">After Loans ({_inr(-s['total_debt'])})</div>
      </a>
      <a href="/mutual-funds" class="kpi-card kpi-tile">
        <div>
          <div class="tile-head"><span class="kpi-label">Effective Equity</span><span class="tile-arrow">MF Plan ↗</span></div>
          <div class="kpi-val">{s['actual_eq_pct']:.1f}%</div>
        </div>
        <div class="kpi-note">Age-{int(s['age'])} Target: ~{s['target_eq_pct']:.0f}% ({_e(eq_note)})</div>
      </a>
      <a href="/stocks" class="kpi-card kpi-tile">
        <div>
          <div class="tile-head"><span class="kpi-label">Unrealized Broker P&amp;L</span><span class="tile-arrow">Stocks ↗</span></div>
          <div class="kpi-val {'pos' if s['broker_pnl'] >= 0 else 'neg'}">{_inr(s['broker_pnl'], True)}</div>
        </div>
        <div class="kpi-note">Invested: {_inr(s['broker_inv'])}</div>
      </a>
      <div class="kpi-card kpi-tile kpi-tile-featured" role="link" tabindex="0"
           onclick="window.location.href='/ai-audit'"
           onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();window.location.href='/ai-audit';}}">
        <div>
          <div class="tile-head"><span class="kpi-label">Stocks Action Summary</span><span class="tile-arrow">Final Call ↗</span></div>
          <div class="kpi-val">{full_exit_tile_num} Execute SELL</div>
        </div>
        <div class="tile-sublinks">
          <a href="/opportunities?filter=BUY" class="tile-mini-pill" style="background:#eff6ff;color:#1d4ed8;border-color:#bfdbfe" onclick="event.stopPropagation()">{st_buy_cnt} BUY</a>
          <a href="/ai-audit?filter=SELL" class="tile-mini-pill tile-mini-sell" onclick="event.stopPropagation()">{full_exit_tile_num} Execute SELL</a>
          <a href="/ai-audit?filter=TRIM" class="tile-mini-pill tile-mini-trim" onclick="event.stopPropagation()">{trim_tile_num} Trim</a>
          <a href="/stocks?action=HOLD" class="tile-mini-pill" onclick="event.stopPropagation()">{fc_hold} Hold</a>
          <a href="/stocks#cross-account" class="tile-mini-pill" onclick="event.stopPropagation()">{h.get('cross_count', 0)} Cross-Acct</a>
        </div>
      </div>
      <div class="kpi-card kpi-tile kpi-tile-featured" role="link" tabindex="0"
           onclick="window.location.href='/mutual-funds'"
           onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();window.location.href='/mutual-funds';}}">
        <div>
          <div class="tile-head"><span class="kpi-label">Mutual Funds Summary</span><span class="tile-arrow">MF Call ↗</span></div>
          <div class="kpi-val">{mf_sell_cnt + mf_trim_cnt} Switch / Trim</div>
        </div>
        <div class="tile-sublinks">
          <a href="/mutual-funds?action=BUY" class="tile-mini-pill" style="background:#eff6ff;color:#1d4ed8;border-color:#bfdbfe" onclick="event.stopPropagation()">{mf_buy_cnt} BUY / SIP</a>
          <a href="/mutual-funds?action=SELL" class="tile-mini-pill tile-mini-sell" onclick="event.stopPropagation()">{mf_sell_cnt} Exit Regular</a>
          <a href="/mutual-funds?action=TRIM" class="tile-mini-pill tile-mini-trim" onclick="event.stopPropagation()">{mf_trim_cnt} Trim / Part-Sw</a>
          <a href="/mutual-funds?action=HOLD" class="tile-mini-pill" onclick="event.stopPropagation()">{mf_hold_cnt} Hold</a>
        </div>
      </div>
    </section>"""

    body = f"""
    <div class="page-header">
      <div>
        <h1 class="page-title">1. Portfolio Overview, Inbox &amp; Goal Plan</h1>
        <p class="page-sub">Investor Age: {s['age']:.1f} yrs (Retire @ {s['ret_age']}) · Valuation Basis: {_e(s['val_basis'])}</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <a href="/stocks" class="btn btn-outline">Go to Stocks Workbench →</a>
        <a href="/mutual-funds" class="btn btn-outline">Go to MF &amp; Tax Plan →</a>
      </div>
    </div>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Today's Data &amp; /inbox Uploader</h2>
          <p class="card-sub">Reads <code>data/inbox/</code> (ICICI Equity/MF, Zerodha XLSX, Fixed Deposits CSV, Other Investments CSV, Equity Ledger)</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <a href="/api/template/fixed_deposits.csv" class="btn btn-outline">↓ Download FD Template (.csv)</a>
          <a href="/api/template/other_investments.csv" class="btn btn-outline">↓ Download Other Investments Template (.csv)</a>
        </div>
      </div>
      <form id="inbox-upload-form" class="upload-zone" onsubmit="return uploadInboxFiles(event)">
        <div>
          <strong>Drop or choose fresh broker export files to update <code>data/inbox/</code></strong>
          <div class="muted">Accepted: <code>*Eqportfolio*.csv</code>, <code>*MFPortfolioData*.xls*</code>, <code>holdings-*.xlsx</code>, <code>fixed_deposits.csv</code>, <code>other_investments.csv</code>, <code>*PortFolioEqtAll*.xls*</code></div>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <input id="inbox-file-input" type="file" name="files" multiple accept=".csv,.xls,.xlsx">
          <button type="submit" class="btn btn-dark">Upload to /inbox &amp; Reload</button>
        </div>
      </form>
      <div class="table-wrap" style="margin-top:12px">
        <table>
          <thead><tr><th>Inbox Filename</th><th>Detected Source</th><th class="num">Size</th><th>Last Updated</th></tr></thead>
          <tbody>{inbox_rows}</tbody>
        </table>
      </div>
    </section>

    {body_tiles_html}

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Smart Alerts &amp; Rebalance Windows</h2>
          <p class="card-sub">T-24 month glide, FD maturity, Regular MF drag, Feb 1–Mar 15 Rebalance, Apr 1–May 31 Corporate NPS</p>
        </div>
      </div>
      <div class="alert-list">{alerts_html}</div>
    </section>

    <div id="net-worth-split" class="card">
      <div class="card-header"><h2 class="card-title">Net Worth &amp; PAN Tax-Bucket Split</h2></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Category</th><th class="num">Amount (Rs.)</th><th>Notes</th></tr></thead>
          <tbody>
            <tr><td><strong>Broker Holdings (Total)</strong></td><td class="num"><strong>{_inr(s['broker_val'])}</strong></td><td>Invested: {_inr(s['broker_inv'])}</td></tr>
            {broker_rows}
            <tr><td>Bank Fixed Deposits &amp; Cash</td><td class="num">{_inr(s['cash_total'])}</td><td>Emergency buffer: {_inr(s['emergency_min'])}</td></tr>
            <tr><td>EPF / PPF / NPS</td><td class="num">{_inr(s['govt_total'])}</td><td>Government fixed income</td></tr>
            <tr><td>Real Estate (Invest + Home)</td><td class="num">{_inr(s['total_re_val'])}</td><td>Invest: {_inr(s['re_invest_val'])} · Home: {_inr(s['re_home_val'])}</td></tr>
            <tr><td>Outstanding Loans</td><td class="num neg">{_inr(-s['total_debt'])}</td><td>Liabilities</td></tr>
            <tr><td><strong>Investable Assets</strong></td><td class="num"><strong>{_inr(s['investable_net_worth'])}</strong></td><td>Financial + investment corpus</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <section id="segment-overview" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Asset Allocation &amp; Segment Investments (Stocks · MFs · ETFs · FDs)</h2>
          <p class="card-sub">Interactive pie chart — hover or tap any slice/row to inspect every Stock, Mutual Fund, ETF &amp; FD inside that segment</p>
        </div>
        <a id="seg-open-btn" href="{_e(init_seg_href)}" class="btn btn-outline">Open {_e(init_seg_name)} ↗</a>
      </div>
      <div class="pie-layout">
        {pie_svg_html}
        <div class="table-wrap">
          <table>
            <thead><tr><th>Segment</th><th class="num">Value</th><th class="num">Share</th></tr></thead>
            <tbody>{alloc_rows}</tbody>
          </table>
        </div>
      </div>
      <div id="segment-detail-panel" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border)">
        <div class="card-header" style="margin-bottom:8px">
          <div>
            <strong id="seg-detail-title">{_e(init_seg_name)} Holdings ({len(init_seg_items)} items)</strong>
            <span class="muted"> · Click any Stock, MF or ETF below to open its full recommendation</span>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Stock / MF / ETF</th><th class="num">Qty &amp; Buy / Cur Price</th><th class="num">Invested</th><th class="num">Current Value</th><th class="num">Profit (P&amp;L)</th><th>Recommendation</th></tr></thead>
            <tbody id="seg-detail-tbody">{init_seg_rows_html}</tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Monthly Surplus Deployment Plan ({_inr(s['surplus'])}/month)</h2>
          <p class="card-sub">Age-adjusted &amp; Goal-horizon mixes (including 65% Aggressive Hybrid + 35% Debt for 3–5 yr bracket)</p>
        </div>
      </div>
      {gap_banner}
      <div class="table-wrap">
        <table>
          <thead><tr><th>Goal</th><th>Status</th><th class="num">Allocated SIP</th><th class="num">Required SIP</th><th>Recommended Asset Mix</th></tr></thead>
          <tbody>{goal_rows}</tbody>
        </table>
      </div>
    </section>
    {ledger_card}
    {fd_other_card}
    """

    extra_js = f"""
    const __SEG_DETAILS = {seg_details_json};

    function _fmtInrJs(v, signed = false) {{
      const n = Math.round(Number(v || 0));
      const absStr = Math.abs(n).toLocaleString('en-IN');
      if (signed) return (n >= 0 ? '+Rs. ' : '-Rs. ') + absStr;
      return (n < 0 ? '-Rs. ' : 'Rs. ') + absStr;
    }}

    function _renderSegBadgeJs(kind, lbl) {{
      const map = {{ SELL: 'badge-sell', TRIM: 'badge-trim', BUY: 'badge-invest', INVEST: 'badge-invest', HOLD: 'badge-hold' }};
      const cls = map[kind] || 'badge-neutral';
      return `<span class="badge ${{cls}}">${{_escHtml(lbl)}}</span>`;
    }}

    function _renderSegmentTable(bucketName, href) {{
      const items = __SEG_DETAILS[bucketName] || [];
      const titleEl = document.getElementById('seg-detail-title');
      const tbodyEl = document.getElementById('seg-detail-tbody');
      const openBtn = document.getElementById('seg-open-btn');
      if (titleEl) titleEl.textContent = `${{bucketName}} Holdings (${{items.length}} items)`;
      if (openBtn && href) {{
        openBtn.href = href;
        openBtn.textContent = `Open ${{bucketName}} ↗`;
      }}
      if (!tbodyEl) return;
      if (!items.length) {{
        tbodyEl.innerHTML = '<tr><td colspan="6" class="muted">No individual items in this segment.</td></tr>';
        return;
      }}
      tbodyEl.innerHTML = items.map(it => {{
        const pnlCls = Number(it.pnl || 0) >= 0 ? 'pos' : 'neg';
        const h = String(it.href || '#');
        const avgP = Number(it.avg_price || 0).toLocaleString('en-IN', {{ minimumFractionDigits: 1, maximumFractionDigits: 1 }});
        const curP = Number(it.ltp || 0).toLocaleString('en-IN', {{ minimumFractionDigits: 1, maximumFractionDigits: 1 }});
        const pct = Number(it.pnl_pct || 0).toFixed(1);
        const pctStr = (Number(it.pnl_pct || 0) >= 0 ? '+' : '') + pct + '%';
        const isin = String(it.isin || '').trim();
        const isinAttr = isin ? ` class="has-isin" data-isin="${{_escHtml(isin)}}" title="ISIN: ${{_escHtml(isin)}}"` : '';
        return `<tr style="cursor:pointer" onclick="window.location.href='${{_escHtml(h)}}'">` +
          `<td><strong${{isinAttr}}>${{_escHtml(it.name)}}</strong><div class="muted">${{_escHtml(it.sub)}}</div></td>` +
          `<td class="num">${{_escHtml(it.qty)}}<div class="muted">Buy Rs. ${{avgP}} / Cur ${{curP}}</div></td>` +
          `<td class="num">${{_fmtInrJs(it.invested)}}</td>` +
          `<td class="num"><strong>${{_fmtInrJs(it.val)}}</strong></td>` +
          `<td class="num ${{pnlCls}}">${{_fmtInrJs(it.pnl, true)}}<div class="muted">(${{pctStr}})</div></td>` +
          `<td><a href="${{_escHtml(h)}}" style="text-decoration:none" onclick="event.stopPropagation()">${{_renderSegBadgeJs(it.action_kind, it.rec)}}</a></td>` +
          `</tr>`;
      }}).join('');
      hydrateMobileTables(tbodyEl.closest('table')?.parentElement || document);
    }}

    function focusPieSlice(idx) {{
      document.querySelectorAll('.pie-slice, tr.alloc-row').forEach(el => {{
        el.classList.toggle('active', String(el.dataset.idx) === String(idx));
      }});
      const slice = document.querySelector(`.pie-slice[data-idx="${{idx}}"]`);
      if (!slice) return;
      const pctEl = document.getElementById('pie-center-pct');
      const lblEl = document.getElementById('pie-center-lbl');
      const valEl = document.getElementById('pie-center-val');
      if (pctEl) pctEl.textContent = slice.dataset.pct || '';
      if (lblEl) {{
        const txt = slice.dataset.label || '';
        lblEl.textContent = txt.length > 18 ? txt.slice(0, 17) + '…' : txt;
      }}
      if (valEl) valEl.textContent = slice.dataset.val || '';
      _renderSegmentTable(slice.dataset.label || '', slice.dataset.href || '');
    }}

    function openPieSegment(idx) {{
      focusPieSlice(idx);
      const panel = document.getElementById('segment-detail-panel');
      if (panel) panel.scrollIntoView({{ behavior: 'smooth', block: 'nearest' }});
    }}

    async function uploadInboxFiles(ev) {{
      ev.preventDefault();
      const input = document.getElementById('inbox-file-input');
      if (!input || !input.files || !input.files.length) {{
        showToast('Choose one or more .csv/.xls/.xlsx files first.');
        return false;
      }}
      const fd = new FormData();
      for (const f of input.files) {{
        fd.append('files', f, f.name);
      }}
      showToast('Uploading to data/inbox/...');
      try {{
        const res = await fetch('/api/upload', {{ method: 'POST', body: fd }});
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Upload failed');
        showToast('Saved ' + out.saved.join(', ') + '. Reloading...');
        setTimeout(() => window.location.reload(), 600);
      }} catch (err) {{
        showToast('Upload error: ' + err.message, 5000);
      }}
      return false;
    }}
    """
    return _render_shell("Overview & Goals", "overview", s["ref_date"], body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def render_stocks_page(data: dict) -> str:
    """Page 2: Stocks & ETFs Workbench with direct Zerodha Kite & ICICI Direct order execution."""
    st = data["stocks"]
    ref_date = st.get("ref_date", "")
    if st.get("empty"):
        return _render_shell(
            "Stocks & ETFs",
            "stocks",
            ref_date,
            f'<div class="card"><h2>Stocks &amp; ETFs</h2><p>{_e(st.get("reason", "No stock holdings found."))}</p></div>',
            auth_enabled=bool((data.get("auth") or {}).get("enabled")),
        )

    # Guardrails
    guardrails_html = []
    if st["stock_cap_alert"]:
        guardrails_html.append(
            f'<div class="alert-item alert-warn"><strong>[STOCK COUNT CAP ALERT]</strong> '
            f'You hold <strong>{st["unique_eq_count"]}</strong> unique Direct Equity stocks (IPS target: <strong>15–20</strong>). '
            f'Executing all recommended full exits removes <strong>{st["full_exit_count"]}</strong> stocks → '
            f'<strong>{st["projected_eq_count"]}</strong> remaining; pause new direct stock buys.</div>'
        )
    else:
        guardrails_html.append(
            f'<div class="alert-item alert-ok"><strong>Stock Count Cap (15–20 Target):</strong> '
            f'Within target ({st["unique_eq_count"]} unique stocks).</div>'
        )
    if st["conc_alerts"]:
        for c in st["conc_alerts"]:
            guardrails_html.append(
                f'<div class="alert-item alert-crit"><strong>[CONCENTRATION ALERT &gt; 8%]</strong> '
                f'{_e(c["symbol"])} is <strong>{c["pct_nw"]:.1f}%</strong> ({_inr(c["val"])}); '
                f'trim ~{c["trim_sh"]} shares ({_inr(c["excess"])}).</div>'
            )
    elif st.get("top_holding"):
        top = st["top_holding"]
        guardrails_html.append(
            f'<div class="alert-item alert-ok"><strong>Single-Stock Concentration (&le; 8% Cap):</strong> '
            f'Passed — largest Direct Equity <strong>{_e(top["symbol"])}</strong> is <strong>{top["pct_nw"]:.1f}%</strong> ({_inr(top["val"])}).</div>'
        )
    sec_alerts = st.get("sector_alerts") or []
    if sec_alerts:
        sec_str = " · ".join(
            f"{_e(a['sector'])}: {a['stock_count']} stocks ({a['pct_eq']:.1f}% eq / {_inr(a['val'])})"
            for a in sec_alerts[:4]
        )
        guardrails_html.append(
            f'<div class="alert-item alert-warn"><strong>[SECTOR CONCENTRATION ALERT (Rule C)]</strong> '
            f'{sec_str}. Avoid adding new single-stock SIPs into crowded sectors.</div>'
        )
    elif st.get("sector_summary"):
        guardrails_html.append(
            '<div class="alert-item alert-ok"><strong>Sector Concentration (Rule C):</strong> '
            'No Direct Equity sector exceeds 20% or 4+ crowded positions.</div>'
        )
    sell_proc = float(st.get("sell_proceeds_est") or 0.0)
    if sell_proc > 0:
        guardrails_html.append(
            f'<div class="alert-item"><strong>[POST-SELL ETF REDEPLOYMENT PLAN]</strong> '
            f'Executing recommended SELLs/TRIMs frees ~<strong>{_inr(sell_proc)}</strong>. '
            f'Avoid adding single-stock clutter — redeploy into liquid Core &amp; Cash ETFs '
            f'(<code>LIQUIDCASE</code>, <code>NIFTYBEES</code>, <code>MID150BEES</code>, <code>JUNIORBEES</code>) using '
            f'<a href="/opportunities#etf-redeploy" style="text-decoration:underline"><strong>Tab 6: ETF Redeployment Plan ↗</strong></a>.</div>'
        )

    sec_summary = st.get("sector_summary") or []
    sec_rows_list: list[str] = []
    for sr in sec_summary:
        sec_name = str(sr["sector"])
        sec_pnl_cls = "pos" if sr["pnl"] >= 0 else "neg"
        st_cls = "SELL" if sr.get("is_crit") else ("TRIM" if sr.get("alert") else "HOLD")
        chips = []
        for item in (sr.get("stocks") or [])[:7]:
            ak = item["action_kind"]
            tag_c = f" ({ak})" if ak in ("SELL", "TRIM") else ""
            chips.append(f'{_e(item["symbol"])}{_e(tag_c)}')
        extra_cnt = max(0, len(sr.get("stocks") or []) - 7)
        if extra_cnt > 0:
            chips.append(f"+{extra_cnt} more")
        sec_stocks_str = ", ".join(chips)
        stop_note = f"{sr['stop_sip_count']} Stop SIP" if sr.get("stop_sip_count") else "OK"
        sec_json = _e(json.dumps(sec_name))
        sec_rows_list.append(
            f'<tr class="sec-row" data-sector="{_e(sec_name)}" style="cursor:pointer" onclick="setSectorFilter({sec_json})">'
            f'<td><strong>{_e(sec_name)}</strong><div class="muted">{sec_stocks_str}</div></td>'
            f'<td class="num"><strong>{sr["stock_count"]}</strong></td>'
            f'<td class="num">{_inr(sr["invested"])}</td>'
            f'<td class="num"><strong>{_inr(sr["val"])}</strong></td>'
            f'<td class="num {sec_pnl_cls}">{_inr(sr["pnl"], True)}<div class="muted">({sr["pnl_pct"]:+.1f}%)</div></td>'
            f'<td class="num"><strong>{sr["pct_eq"]:.1f}%</strong><div class="muted">{sr["pct_nw"]:.1f}% NW</div></td>'
            f'<td>{_badge_for_action(st_cls, sr["status"])}<div class="muted" style="font-size:11px;margin-top:3px">{sr["sell_trim_count"]} Sell/Trim · {_e(stop_note)}</div></td>'
            f'</tr>'
        )
    sec_rows_html = "".join(sec_rows_list) or '<tr><td colspan="7" class="muted">No Direct Equity sectors found.</td></tr>'
    all_sectors = [str(sr["sector"]) for sr in sec_summary]
    if any(r.get("sector") == "ETF / Gold / Index" for r in st.get("core_positions", [])):
        all_sectors.append("ETF / Gold / Index")
    sec_filter_opts = '<option value="ALL">All Sectors</option>' + "".join(
        f'<option value="{_e(s_nm)}">{_e(s_nm)}</option>'
        for s_nm in all_sectors
    )

    # Cross-account rows
    cross_rows = []
    for p in st["cross_accounts"]:
        sym = p["symbol"]
        ltp = float(p["sell_ltp"] or 0.0)
        act_kind = p["action_kind"]
        bucket_tag = "Spouse" if "Spouse" in p.get("sell_broker", "") else "Self"
        t_brk = p.get("target_broker", "ICICI Direct")
        short_lbl = "Zerodha " if "zerodha" in t_brk.lower() else "ICICI "
        btn_html = (
            _broker_action_buttons(t_brk, sym, "SELL", p["order_qty"], ltp,
                                   label=short_lbl + f"SELL {p['order_qty']}")
            if p["order_qty"] > 0 else ""
        )
        amt_txt = _inr(p["sell_amt"]) if p["sell_qty"] > 0 else f"Hold (opt. trim {p['part_qty']} sh)"
        cross_tax = f'<div class="muted">FIFO: {_e(p["tax_lot_note"])}</div>' if p.get("tax_lot_note") else ""
        ai_chip = _render_ai_gist_chip(p.get("ai_verdict"), sym)
        sec_lbl = str(p.get("sector") or "Unclassified")
        sip_html = _render_sip_badge(p.get("sip_kind", "STOP"), p.get("sip_call", "SIP: STOP"), p.get("sip_reason", ""))
        sym_html = _render_stock_title(
            sym,
            company_name=p.get("company_name", ""),
            broker_symbol=p.get("broker_symbol", ""),
            isin=p.get("isin", ""),
            extra_codes=p.get("broker_codes_str", ""),
            subtitle=f"Sector: {sec_lbl}",
        )
        s_blob = _stock_search_blob(
            sym, p.get("company_name", ""), p.get("broker_symbol", ""), p.get("isin", ""), f'{p.get("broker_codes_str", "")} {sec_lbl}'
        )
        cross_rows.append(
            f'<tr class="stock-row" data-symbol="{_e(sym)}" data-search="{_e(s_blob)}" data-action="{act_kind}" data-pan="{bucket_tag}" data-sector="{_e(sec_lbl)}" data-sip="{_e(p.get("sip_kind", "STOP"))}">'
            f'<td>{sym_html}{cross_tax}</td>'
            f'<td>{_e(p["s_str"])}</td>'
            f'<td>{_e(p["w_str"])}</td>'
            f'<td>{sip_html}{_badge_for_action(act_kind, "Shares: " + p["action"])}</td>'
            f'<td><strong>{p["sell_qty"] if p["sell_qty"] > 0 else "HOLD"}</strong> <span class="muted">{_e(amt_txt)}</span>{btn_html}</td>'
            f'<td class="sig">{_badge_for_verdict(p["signal"]["verdict"], sym, p["signal"]["summary"])}<div style="margin-top:4px">{_render_signal_pills(sym, p["signal"]["verdict"], p["signal"]["summary"])}</div>{ai_chip}</td>'
            f'<td class="sig">{_e(p["rationale"])}</td>'
            f'</tr>'
        )

    # Loss tail rows (SELL/TRIM grouped first; HOLD ordered by proximity to falling into TRIM/SELL)
    loss_rows = []
    for r in st["loss_tails"]:
        sym = r["symbol"]
        act_kind = r["action_kind"]
        pan_tag = "Spouse" if str(r["b_short"]).startswith("Spouse") else "Self"
        btn_html = (
            _broker_action_buttons(r["broker"], sym, "SELL", r["sell_qty"], r["ltp"])
            if r["sell_qty"] > 0 else ""
        )
        act_label = f"SELL {r['sell_qty']}/{r['qty']} ({_inr(r['sell_amt'])})" if r["sell_qty"] > 0 else f"HOLD (0/{r['qty']})"
        tax_sub = f'<div class="muted">{_e(r["tax_lot_note"])}</div>' if r.get("tax_lot_note") else ""
        risk_badge = (
            '<div style="margin-top:4px"><span class="badge badge-trim">Borderline · 1pt above TRIM</span></div>'
            if act_kind == "HOLD" and int(r.get("score", 99)) == 2
            else ""
        )
        ai_chip = _render_ai_gist_chip(r.get("ai_verdict"), sym)
        avg_buy = float(r.get("avg_price") or r.get("ltp") or 0.0)
        inv_val = float(r.get("invested") or max(0.0, r["val"] - r["pnl"]))
        pnl_pct = float(r.get("pnl_pct") or ((r["pnl"] / inv_val * 100.0) if inv_val > 0 else 0.0))
        rec_link = f'<div style="margin-top:4px"><a href="/ai-audit?symbol={_e(sym)}#ai-res-{_e(sym)}" class="muted" style="text-decoration:underline">View Recommendation ↗</a></div>'
        sec_lbl = str(r.get("sector") or "Unclassified")
        sip_html = _render_sip_badge(r.get("sip_kind", "PAUSE"), r.get("sip_call", "SIP: PAUSE"), r.get("sip_reason", ""))
        sym_html = _render_stock_title(
            sym,
            company_name=r.get("company_name", ""),
            broker_symbol=r.get("broker_symbol", ""),
            isin=r.get("isin", ""),
            broker=r.get("broker", ""),
            subtitle=f"Sector: {sec_lbl}",
        )
        s_blob = _stock_search_blob(sym, r.get("company_name", ""), r.get("broker_symbol", ""), r.get("isin", ""), sec_lbl)
        loss_rows.append(
            f'<tr class="stock-row" data-symbol="{_e(sym)}" data-search="{_e(s_blob)}" data-action="{act_kind}" data-pan="{pan_tag}" data-sector="{_e(sec_lbl)}" data-sip="{_e(r.get("sip_kind", "PAUSE"))}">'
            f'<td>{sym_html}</td>'
            f'<td>{_e(r["b_short"])}{tax_sub}</td>'
            f'<td class="num">{r["qty"]}<div class="muted">Buy Rs. {avg_buy:,.1f} / LTP {r["ltp"]:,.1f}</div></td>'
            f'<td>{sip_html}{_badge_for_action(act_kind, act_label)}{btn_html}{rec_link}</td>'
            f'<td class="num">{_inr(r["val"])}<div class="muted">Inv: {_inr(inv_val)}</div></td>'
            f'<td class="num neg">{_inr(r["pnl"], True)}<div class="muted">({pnl_pct:+.1f}%)</div></td>'
            f'<td>{_badge_for_verdict(r["verdict"], sym, r["summary"])}{risk_badge}</td>'
            f'<td class="sig">{_render_signal_pills(sym, r["verdict"], r["summary"])}{ai_chip}</td>'
            f'</tr>'
        )

    # Micro gain rows (SELL first, HOLD later)
    micro_rows = []
    for r in st["micro_gains"]:
        sym = r["symbol"]
        act_kind = r["action_kind"]
        pan_tag = "Spouse" if str(r["b_short"]).startswith("Spouse") else "Self"
        if r["sell_qty"] > 0:
            act_label = f"SELL {r['sell_qty']}/{r['qty']} ({_inr(r['sell_amt'])})"
            btn_html = _broker_action_buttons(r["broker"], sym, "SELL", r["sell_qty"], r["ltp"])
        else:
            act_label = f"HOLD or +{_inr(r['topup_amt'])} (~{r['topup_sh']} sh)"
            btn_html = _broker_action_buttons("Zerodha", sym, "BUY", max(1, r["topup_sh"]), r["ltp"],
                                              label=f"Kite BUY {r['topup_sh']}")
        tax_sub = f'<div class="muted">{_e(r["tax_lot_note"])}</div>' if r.get("tax_lot_note") else ""
        ai_chip = _render_ai_gist_chip(r.get("ai_verdict"), sym)
        avg_buy = float(r.get("avg_price") or r.get("ltp") or 0.0)
        inv_val = float(r.get("invested") or max(0.0, r["val"] - r["pnl"]))
        pnl_pct = float(r.get("pnl_pct") or ((r["pnl"] / inv_val * 100.0) if inv_val > 0 else 0.0))
        rec_link = f'<div style="margin-top:4px"><a href="/ai-audit?symbol={_e(sym)}#ai-res-{_e(sym)}" class="muted" style="text-decoration:underline">View Recommendation ↗</a></div>'
        sec_lbl = str(r.get("sector") or "Unclassified")
        sip_html = _render_sip_badge(r.get("sip_kind", "PAUSE"), r.get("sip_call", "SIP: PAUSE"), r.get("sip_reason", ""))
        sym_html = _render_stock_title(
            sym,
            company_name=r.get("company_name", ""),
            broker_symbol=r.get("broker_symbol", ""),
            isin=r.get("isin", ""),
            broker=r.get("broker", ""),
            subtitle=f"Sector: {sec_lbl}",
        )
        s_blob = _stock_search_blob(sym, r.get("company_name", ""), r.get("broker_symbol", ""), r.get("isin", ""), sec_lbl)
        micro_rows.append(
            f'<tr class="stock-row" data-symbol="{_e(sym)}" data-search="{_e(s_blob)}" data-action="{act_kind}" data-pan="{pan_tag}" data-sector="{_e(sec_lbl)}" data-sip="{_e(r.get("sip_kind", "PAUSE"))}">'
            f'<td>{sym_html}</td>'
            f'<td>{_e(r["b_short"])}{tax_sub}</td>'
            f'<td class="num">{r["qty"]}<div class="muted">Buy Rs. {avg_buy:,.1f} / LTP {r["ltp"]:,.1f}</div></td>'
            f'<td>{sip_html}{_badge_for_action(act_kind, act_label)}{btn_html}{rec_link}</td>'
            f'<td class="num">{_inr(r["val"])}<div class="muted">Inv: {_inr(inv_val)}</div></td>'
            f'<td class="num pos">{_inr(r["pnl"], True)}<div class="muted">({pnl_pct:+.1f}%)</div></td>'
            f'<td>{_badge_for_verdict(r["verdict"], sym, r["summary"])}</td>'
            f'<td class="sig">{_render_signal_pills(sym, r["verdict"], r["summary"])}{ai_chip}</td>'
            f'</tr>'
        )

    # Core rows (SELL / TRIM first, HOLD & ETFs later)
    core_rows = []
    for r in st["core_positions"]:
        sym = r["symbol"]
        act_kind = r["action_kind"]
        pan_tag = "Spouse" if str(r["b_short"]).startswith("Spouse") else "Self"
        short_lbl = "Kite " if "zerodha" in str(r["broker"]).lower() else "ICICI "
        btn_html = (
            _broker_action_buttons(r["broker"], sym, "SELL", r["sell_qty"], r["ltp"],
                                   label=short_lbl + f"SELL {r['sell_qty']}")
            if r["sell_qty"] > 0 else ""
        )
        if r["sell_qty"] > 0:
            rec_txt = f"{act_kind} {r['sell_qty']}/{r['qty']} ({_inr(r['sell_amt'])})"
        else:
            rec_txt = f"HOLD ({r['qty']} sh)"
        pnl_cls = "pos" if r["pnl"] >= 0 else "neg"
        tax_sub = f'<div class="muted">{_e(r["tax_lot_note"])}</div>' if r.get("tax_lot_note") else ""
        ai_chip = _render_ai_gist_chip(r.get("ai_verdict"), sym)
        avg_buy = float(r.get("avg_price") or r.get("ltp") or 0.0)
        inv_val = float(r.get("invested") or max(0.0, r["val"] - r["pnl"]))
        pnl_pct = float(r.get("pnl_pct") or ((r["pnl"] / inv_val * 100.0) if inv_val > 0 else 0.0))
        rec_link = f'<div style="margin-top:4px"><a href="/ai-audit?symbol={_e(sym)}#ai-res-{_e(sym)}" class="muted" style="text-decoration:underline">Final Recommendation ↗</a></div>'
        sec_lbl = str(r.get("sector") or "Unclassified")
        sip_html = _render_sip_badge(r.get("sip_kind", "PAUSE"), r.get("sip_call", "SIP: PAUSE"), r.get("sip_reason", ""))
        sym_html = _render_stock_title(
            sym,
            company_name=r.get("company_name", ""),
            broker_symbol=r.get("broker_symbol", ""),
            isin=r.get("isin", ""),
            broker=r.get("broker", ""),
            subtitle=f"{r['asset']} · {sec_lbl}",
        )
        s_blob = _stock_search_blob(sym, r.get("company_name", ""), r.get("broker_symbol", ""), r.get("isin", ""), sec_lbl)
        core_rows.append(
            f'<tr class="stock-row" data-symbol="{_e(sym)}" data-search="{_e(s_blob)}" data-action="{act_kind}" data-pan="{pan_tag}" data-sector="{_e(sec_lbl)}" data-sip="{_e(r.get("sip_kind", "PAUSE"))}">'
            f'<td>{sym_html}</td>'
            f'<td>{_e(r["b_short"])}{tax_sub}</td>'
            f'<td class="num">{r["qty"]}<div class="muted">Buy Rs. {avg_buy:,.1f} / LTP {r["ltp"]:,.1f}</div></td>'
            f'<td class="num">{_inr(r["val"])}<div class="muted">Inv: {_inr(inv_val)}</div></td>'
            f'<td class="num {pnl_cls}">{_inr(r["pnl"], True)}<div class="muted">({pnl_pct:+.1f}%)</div></td>'
            f'<td>{sip_html}{_badge_for_action(act_kind, rec_txt)}{btn_html}{rec_link}</td>'
            f'<td>{_badge_for_verdict(r["verdict"], sym, r["summary"])}<div style="margin-top:4px">{_render_signal_pills(sym, r["verdict"], r["summary"])}</div>{ai_chip}</td>'
            f'</tr>'
        )

    verif_map = st.get("verifications") or {}
    pre_exit_list = st.get("pre_exit_prompts", [])
    fresh_cnt = sum(
        1 for p in pre_exit_list
        if verif_map.get(p["symbol"], {}).get("answer") and not verif_map.get(p["symbol"], {}).get("is_stale")
    )
    stale_cnt = sum(
        1 for p in pre_exit_list
        if verif_map.get(p["symbol"], {}).get("answer") and verif_map.get(p["symbol"], {}).get("is_stale")
    )
    pending_cnt = max(0, len(pre_exit_list) - fresh_cnt - stale_cnt)

    lb = st["loss_by_bucket"]
    loss_summary_str = " · ".join(
        f"{_e(brk)} = <strong>{_inr(amt)}</strong>"
        for brk, amt in sorted(lb.items())
    ) or "None"
    body = f"""
    <div class="page-header">
      <div>
        <h1 class="page-title">2. Stocks &amp; ETFs Action Workbench</h1>
        <p class="page-sub">Accounts mapped dynamically via <code>broker_tax_buckets</code> · Click any SELL/BUY button to execute on Zerodha Kite or ICICI Direct</p>
      </div>
    </div>

    <section class="broker-bar">
      <div>
        <strong>Direct Broker Execution (Zerodha Kite &amp; ICICI Direct)</strong>
        <div class="muted">Enter a Kite Connect <code>api_key</code> for 1-click multi-stock <code>kite.zerodha.com/connect/basket</code> POST, or leave blank to copy order tickets + open Kite Holdings / ICICI Direct + download Zerodha Basket JSON.</div>
      </div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <input id="kite-api-key" class="input-sm" type="text" placeholder="Optional Kite api_key...">
        <button type="button" class="btn btn-dark" onclick="runSelectedKiteBasket()">Execute Selected in Kite (<span id="basket-count">0</span>)</button>
        <button type="button" class="btn btn-outline" onclick="downloadZerodhaBasketJson()">Export Zerodha Basket JSON</button>
        <a href="https://secure.icicidirect.com" target="_blank" rel="noopener" class="btn btn-outline">Open ICICI Direct ↗</a>
      </div>
    </section>

    <div class="toolbar">
      <div class="pill-group">
        <button type="button" class="filter-pill active" data-act="ALL" onclick="setActionFilter('ALL', this)">All Rows</button>
        <button type="button" class="filter-pill" data-act="SELL" onclick="setActionFilter('SELL', this)">SELL / Harvest</button>
        <button type="button" class="filter-pill" data-act="TRIM" onclick="setActionFilter('TRIM', this)">TRIM</button>
        <button type="button" class="filter-pill" data-act="INVEST" onclick="setActionFilter('INVEST', this)">BUY / Consolidate</button>
        <button type="button" class="filter-pill" data-act="HOLD" onclick="setActionFilter('HOLD', this)">HOLD</button>
        <a href="/opportunities?filter=BUY" class="filter-pill" style="text-decoration:none;background:#eff6ff;color:#1d4ed8;border-color:#bfdbfe">New BUY Ideas (Tab 6) ↗</a>
        <a href="/ai-audit" class="filter-pill" style="text-decoration:none;background:#fef2f2;color:#991b1b;border-color:#fecaca">Final Exit Calls (Tab 4) ↗</a>
      </div>
      <div class="pill-group">
        <button type="button" class="filter-pill pan-pill active" onclick="setPanFilter('ALL', this)">All PANs</button>
        <button type="button" class="filter-pill pan-pill" onclick="setPanFilter('Self', this)">Self PAN</button>
        <button type="button" class="filter-pill pan-pill" onclick="setPanFilter('Spouse', this)">Spouse PAN</button>
        <select id="sector-filter" class="input-sm" style="max-width:210px" onchange="setSectorFilter(this.value)">{sec_filter_opts}</select>
        <select id="sip-filter" class="input-sm" onchange="setSipFilter(this.value)">
          <option value="ALL">All SIP Calls</option>
          <option value="CONTINUE">SIP: CONTINUE</option>
          <option value="PAUSE">SIP: PAUSE</option>
          <option value="STOP">SIP: STOP</option>
        </select>
        <input id="sym-search" class="input-sm" type="search" placeholder="Search symbol, company, sector, ISIN..." oninput="applyStockFilters()">
      </div>
    </div>

    <section class="card">
      <div class="card-header"><h2 class="card-title">IPS Compliance Guardrails</h2></div>
      <div class="alert-list">{''.join(guardrails_html)}</div>
    </section>

    <details id="sector-concentration" class="card">
      <summary style="cursor:pointer;font-weight:700">Sector Concentration &amp; Basket Exposure (Rule C · {len(sec_summary)} Direct Equity Sectors) — Expand &amp; click any sector to filter ▾</summary>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0">
        <span class="muted">Guideline 5 separates <strong>fresh SIP flow</strong> (<code>SIP: CONTINUE / PAUSE / STOP</code>) from <strong>existing shares</strong> (<code>HOLD / TRIM / SELL</code>).</span>
        <button type="button" class="btn-xs btn-copy" onclick="setSectorFilter('ALL')">Show All Sectors</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Sector / Industry &amp; Stocks</th><th class="num">Stocks</th><th class="num">Invested</th><th class="num">Current Value</th><th class="num">Profit (P&amp;L)</th><th class="num">% of Equities</th><th>Sector Status &amp; SIPs</th></tr></thead>
          <tbody>{sec_rows_html}</tbody>
        </table>
      </div>
    </details>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">A. Tax-Loss Harvesting &amp; Quality-Dip Review (&lt; Rs. 25k, Loss &lt; 0 | {len(st['loss_tails'])} Stocks)</h2>
          <p class="card-sub">SELL &amp; TRIM stocks grouped together first; HOLD stocks ordered by risk of falling into TRIM/SELL · Harvestable Loss: {loss_summary_str}</p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol</th><th>Tax Bucket</th><th class="num">Qty &amp; Buy / LTP</th><th>Action &amp; Execute</th><th class="num">Value &amp; Inv</th><th class="num">Profit (P&amp;L)</th><th>Verdict</th><th>Signals &amp; AI Gist</th></tr></thead>
          <tbody>{''.join(loss_rows)}</tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">B. Non-Loss Micro-Positions (&lt; Rs. 25k, P&amp;L &ge; 0 | {len(st['micro_gains'])} Stocks)</h2>
          <p class="card-sub">SELL / prune candidates listed first; HOLD / consolidate candidates listed later.</p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol</th><th>Tax Bucket</th><th class="num">Qty &amp; Buy / LTP</th><th>Action &amp; Execute</th><th class="num">Value &amp; Inv</th><th class="num">Profit (P&amp;L)</th><th>Verdict</th><th>Signals &amp; AI Gist</th></tr></thead>
          <tbody>{''.join(micro_rows)}</tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">C. Core Stock &amp; ETF Positions (&ge; Rs. 25k | {len(st['core_positions'])} Positions)</h2>
          <p class="card-sub">SELL &amp; 25% TRIM candidates first; HOLD compounders &amp; core ETFs later.</p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol</th><th>Tax Bucket</th><th class="num">Qty &amp; Buy / LTP</th><th class="num">Value &amp; Inv</th><th class="num">Profit (P&amp;L)</th><th>Recommendation &amp; Execute</th><th>Verdict, YoY Signals &amp; AI Gist</th></tr></thead>
          <tbody>{''.join(core_rows)}</tbody>
        </table>
      </div>
    </section>

    <section id="cross-account" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">D. Cross-Account Holdings ({len(st['cross_accounts'])} Stocks Across Multiple Accounts — Low Priority / Later Consolidation)</h2>
          <p class="card-sub">Low priority for immediate action: separate-PAN core holdings are not threatened if kept untouched; consolidate small primary-account stubs later when convenient.</p>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol</th><th>Primary / Small Leg (Qty / Val / P&amp;L)</th><th>Core / Spouse Leg (Qty / Val / P&amp;L)</th><th>Action</th><th>Order &amp; Execute</th><th>Signals &amp; AI Gist</th><th>Rationale</th></tr></thead>
          <tbody>{''.join(cross_rows)}</tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">E. Pre-Exit AI Verification Prompts (IPS [1.3.D])</h2>
          <p class="card-sub">Inline <strong>AI: HOLD / SELL / TRIM</strong> gists appear on matching rows above; full answers &amp; timestamps live in the <strong>AI Exit Audit</strong> tab: <strong>{fresh_cnt} Fresh</strong> (&le; 7d) · <strong>{stale_cnt} Stale</strong> (&gt; 7d) · <strong>{pending_cnt} Pending</strong></p>
        </div>
        <a href="/ai-audit" class="btn btn-primary">Open 4. AI Exit Audit (1.3.D) →</a>
      </div>
    </section>
    """

    extra_js = """
    window.__actFilter = 'ALL';
    window.__panFilter = 'ALL';
    window.__sectorFilter = 'ALL';
    window.__sipFilter = 'ALL';

    function setActionFilter(act, btn) {
      window.__actFilter = act;
      document.querySelectorAll('.toolbar .filter-pill:not(.pan-pill)').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
      applyStockFilters();
    }

    document.addEventListener('DOMContentLoaded', () => {
      const llmSel = document.getElementById('ai-llm-select');
      const savedLlm = localStorage.getItem('pa_llm_choice');
      if (llmSel && savedLlm) {
        const opt = Array.from(llmSel.options).find(o => o.value === savedLlm && !o.disabled);
        if (opt) llmSel.value = savedLlm;
      }
      const params = new URLSearchParams(window.location.search);
      const actParam = (params.get('action') || params.get('filter') || '').trim().toUpperCase();
      if (actParam) {
        const mapped = actParam === 'BUY' ? 'INVEST' : actParam;
        const btn = document.querySelector(`.toolbar .filter-pill[data-act="${mapped}"]`);
        if (btn) setActionFilter(mapped, btn);
      }
    });

    function setPanFilter(pan, btn) {
      window.__panFilter = pan;
      document.querySelectorAll('.toolbar .pan-pill').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
      applyStockFilters();
    }

    function setSectorFilter(sec) {
      window.__sectorFilter = sec || 'ALL';
      const sel = document.getElementById('sector-filter');
      if (sel) sel.value = window.__sectorFilter;
      document.querySelectorAll('tr.sec-row').forEach(r => {
        r.style.background = (window.__sectorFilter !== 'ALL' && r.dataset.sector === window.__sectorFilter) ? '#eff6ff' : '';
      });
      applyStockFilters();
    }

    function setSipFilter(sip) {
      window.__sipFilter = sip || 'ALL';
      applyStockFilters();
    }

    function applyStockFilters() {
      const q = (document.getElementById('sym-search')?.value || '').trim().toUpperCase();
      document.querySelectorAll('tr.stock-row').forEach(row => {
        const hay = (row.dataset.search || row.dataset.symbol || '').toUpperCase();
        const act = row.dataset.action || '';
        const pan = row.dataset.pan || '';
        const sec = row.dataset.sector || '';
        const sip = row.dataset.sip || '';
        const matchAct = window.__actFilter === 'ALL' || act === window.__actFilter;
        const matchPan = window.__panFilter === 'ALL' || pan === window.__panFilter;
        const matchSec = window.__sectorFilter === 'ALL' || sec === window.__sectorFilter;
        const matchSip = window.__sipFilter === 'ALL' || sip === window.__sipFilter;
        const matchQ = !q || hay.includes(q);
        row.style.display = (matchAct && matchPan && matchSec && matchSip && matchQ) ? '' : 'none';
      });
    }

    function collectSelectedKiteOrders() {
      const orders = [];
      document.querySelectorAll('.kite-basket-cb:checked').forEach(cb => {
        orders.push({
          variety: 'regular',
          exchange: 'NSE',
          tradingsymbol: cb.dataset.symbol,
          transaction_type: cb.dataset.txn || 'SELL',
          quantity: parseInt(cb.dataset.qty || '1', 10),
          order_type: 'MARKET',
          product: 'CNC'
        });
      });
      return orders;
    }

    function updateBasketCount() {
      const el = document.getElementById('basket-count');
      if (el) el.textContent = String(document.querySelectorAll('.kite-basket-cb:checked').length);
    }

    function runSelectedKiteBasket() {
      const orders = collectSelectedKiteOrders();
      if (!orders.length) {
        showToast('Tick one or more Zerodha Basket checkboxes first.');
        return;
      }
      if (!submitKiteBasketPayload(orders)) {
        copyText(JSON.stringify(orders), 'No Kite API key set — copied basket JSON & opening Kite Holdings.');
        window.open('https://kite.zerodha.com/holdings', '_blank', 'noopener');
      }
    }

    function downloadZerodhaBasketJson() {
      let orders = collectSelectedKiteOrders();
      if (!orders.length) {
        document.querySelectorAll('.kite-basket-cb[data-txn="SELL"]').forEach(cb => {
          orders.push({
            variety: 'regular',
            exchange: 'NSE',
            tradingsymbol: cb.dataset.symbol,
            transaction_type: 'SELL',
            quantity: parseInt(cb.dataset.qty || '1', 10),
            order_type: 'MARKET',
            product: 'CNC'
          });
        });
      }
      if (!orders.length) {
        showToast('No Zerodha orders available for basket export.');
        return;
      }
      const blob = new Blob([JSON.stringify(orders, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'zerodha_kite_basket.json';
      a.click();
      URL.revokeObjectURL(url);
      showToast('Downloaded zerodha_kite_basket.json (' + orders.length + ' order(s)).');
    }

    document.addEventListener('change', (ev) => {
      if (ev.target && ev.target.classList && ev.target.classList.contains('kite-basket-cb')) {
        updateBasketCount();
      }
    });
    """
    return _render_shell("Stocks & ETFs", "stocks", ref_date, body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def render_ai_audit_page(data: dict) -> str:
    """Page 4: IPS [1.3.D] Quantitative Scorecard + Pre-Exit AI Verification with actionable execution."""
    st = data["stocks"]
    ref_date = st.get("ref_date", "")
    if st.get("empty"):
        return _render_shell(
            "AI Exit Audit (1.3.D)",
            "ai",
            ref_date,
            f'<div class="card"><h2>AI Exit Audit</h2><p>{_e(st.get("reason", "No stock holdings found."))}</p></div>',
            auth_enabled=bool((data.get("auth") or {}).get("enabled")),
        )

    verif_map = st.get("verifications") or {}
    pre_exit_list = st.get("pre_exit_prompts", [])
    latest_decisions = st.get("latest_decisions") or {}
    dec_hist = st.get("decision_history") or []
    fresh_cnt = 0
    stale_cnt = 0
    pending_cnt = 0
    sell_cnt = 0
    trim_cnt = 0
    verify_cnt = 0
    hold_cnt = 0
    hedged_cnt = 0
    rows_html: list[str] = []

    for p in pre_exit_list:
        sym = p["symbol"]
        v = verif_map.get(sym)
        qe = p.get("quant_eval") or {}
        q_score = qe.get("score")
        cov_pct = qe.get("coverage_pct")
        qual_score = qe.get("quality_score")
        traj = str(qe.get("trajectory") or "N/A")
        val_lbl = str(qe.get("valuation_label") or "Valuation N/A")
        q_call = str(qe.get("final_call") or p["act"])
        q_kind = str(qe.get("action_kind") or "HOLD").upper()
        c_kind = str(qe.get("consistency_kind") or "PENDING")
        rec_qty = int(qe.get("rec_qty") or 0)
        hold_info = p.get("holding") or {}

        if q_kind == "SELL":
            sell_cnt += 1
        elif q_kind == "TRIM":
            trim_cnt += 1
        elif q_kind == "VERIFY":
            verify_cnt += 1
        else:
            hold_cnt += 1
        if c_kind in ("HEDGED_RESOLVED", "QUANT_OVERRIDE", "QUANT_OVERRIDE_HOLD", "CORE_CONFLICT"):
            hedged_cnt += 1

        if v and v.get("answer"):
            is_stale = bool(v.get("is_stale"))
            if is_stale:
                stale_cnt += 1
                freshness_state = "STALE"
                age_badge = (
                    f'<span class="badge badge-trim">Stale ({_e(v.get("age_label", ">7d"))}) · Re-validate (&gt;7d old)</span>'
                )
                box_cls = "sig-explain-box"
                stale_note = '<div class="alert-item alert-warn" style="margin-top:6px;padding:7px 10px;font-size:12px">This AI verification is more than 1 week old. Suggest clicking <strong>Re-validate</strong> to refresh Screener quarters &amp; NSE filings before trading.</div>'
            else:
                fresh_cnt += 1
                freshness_state = "FRESH"
                age_badge = (
                    f'<span class="badge badge-hold">Fresh ({_e(v.get("age_label", "Today"))})</span>'
                )
                box_cls = "sig-explain-box focused"
                stale_note = ""

            given_at = _e(v.get("verified_at") or v.get("as_of") or "-")
            tools_txt = _e(", ".join(v.get("tools_used", [])))
            ai_gist = p.get("ai_verdict") or {}
            gist_cls = _e(ai_gist.get("classification") or ai_gist.get("call") or "")
            gist_pill = f' · <span class="badge badge-neutral">{gist_cls}</span>' if gist_cls else ""
            v_html = (
                f'<div id="ai-res-{_e(sym)}" class="{box_cls}" style="margin-top:8px">'
                f'<details class="ai-details">'
                f'<summary>'
                f'<span><strong>{_e(v.get("engine", "ollama"))}</strong> · Given: <strong>{given_at}</strong> {age_badge}{gist_pill}</span>'
                f'</summary>'
                f'<div class="muted" style="font-size:11px;margin-top:6px">Tools: {tools_txt}</div>'
                f'<div class="ai-answer-body">{_e(v.get("answer", ""))}</div>'
                f'</details>'
                f'{stale_note}'
                f'</div>'
            )
        else:
            pending_cnt += 1
            freshness_state = "PENDING"
            v_html = (
                f'<div id="ai-res-{_e(sym)}" class="muted" style="margin-top:8px">'
                f'<span class="badge badge-neutral">Not Verified Yet</span> '
                f'Click <strong>Run AI Verify</strong> to fetch Screener quarterly results + NSE corporate filings via Ollama.'
                f'</div>'
            )

        # Quantitative 3-Axis Scorecard Box
        score_str = f"{q_score}/100" if q_score is not None else "N/A"
        cov_str = f"Coverage {cov_pct}%" if cov_pct is not None else "Coverage N/A"
        if c_kind == "INSUFFICIENT_DATA":
            c_badge = '<span class="badge badge-neutral">Insufficient Data (&lt;55% Coverage)</span>'
        elif c_kind == "CORE_CONFLICT":
            c_badge = '<span class="badge badge-trim">Core Conflict Gate → Review</span>'
        elif c_kind in ("HEDGED_RESOLVED", "QUANT_OVERRIDE"):
            c_badge = '<span class="badge badge-sell">AI Hedged → Quant SELL</span>'
        elif c_kind == "QUANT_OVERRIDE_HOLD":
            c_badge = '<span class="badge badge-invest">Quant Overrides AI → HOLD</span>'
        elif c_kind == "ALIGNED":
            c_badge = '<span class="badge badge-hold">AI &amp; Quant Aligned</span>'
        else:
            c_badge = '<span class="badge badge-neutral">Quant Only (AI Pending)</span>'

        qual_str = f"{qual_score}/100" if qual_score is not None else "N/A"
        s_delta = p.get("score_delta") or {}
        delta_chip = ""
        if s_delta.get("delta") is not None:
            d_val = int(s_delta["delta"])
            d_cls = "sig-pill-good" if d_val > 0 else ("sig-pill-warn" if d_val < 0 else "")
            delta_chip = f'<span class="sig-pill {d_cls}" style="cursor:default"><strong>Trend Δ:</strong> {d_val:+d} vs {_e(s_delta.get("prev_date"))}</span>'
        axes_bar = (
            f'<div class="sig-pills" style="margin-top:6px">'
            f'<span class="sig-pill sig-pill-good" style="cursor:default"><strong>Quality:</strong> {_e(qual_str)}</span>'
            f'<span class="sig-pill" style="cursor:default"><strong>Trajectory:</strong> {_e(traj)}</span>'
            f'<span class="sig-pill" style="cursor:default"><strong>Valuation:</strong> {_e(val_lbl)}</span>'
            f'<span class="sig-pill" style="cursor:default">{_e(cov_str)}</span>'
            f'{delta_chip}'
            f'</div>'
        )
        pillar_chips = "".join(
            f'<span class="sig-pill" style="cursor:default">{_e(pl)}</span>'
            for pl in (qe.get("pillars") or [])
        )
        quant_box = (
            f'<div class="kpi-card" style="padding:10px 12px;margin-top:8px;background:#f8fafc">'
            f'<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center">'
            f'<div>{_badge_for_action(q_kind, f"{q_call} ({score_str})")} {c_badge}</div>'
            f'</div>'
            f'{axes_bar}'
            f'<div style="font-size:12px;color:var(--text);margin-top:6px">{_e(qe.get("consistency", ""))}</div>'
            f'<div class="sig-pills" style="margin-top:6px">{pillar_chips}</div>'
            f'</div>'
        )

        # Evaluated Trade Action & Broker Execution + Human Decision Approval Log
        brk = str(hold_info.get("broker") or "ICICI Direct")
        b_short = str(hold_info.get("b_short") or brk)
        qty_held = int(hold_info.get("qty") or 0)
        ltp = float(hold_info.get("ltp") or 0.0)
        val_held = float(hold_info.get("val") or 0.0)
        pnl_held = float(hold_info.get("pnl") or 0.0)
        tax_note = str(hold_info.get("tax_lot_note") or "")
        pnl_cls = "pos" if pnl_held >= 0 else "neg"
        hold_meta = (
            f'<div class="muted" style="margin-bottom:6px">'
            f'<strong>{_e(b_short)}</strong> · {qty_held} sh ({_inr(val_held)} · '
            f'<span class="{pnl_cls}">{_inr(pnl_held, True)}</span>)'
            + (f'<br>FIFO: {_e(tax_note)}' if tax_note else '')
            + '</div>'
            if qty_held > 0 else ""
        )
        if q_kind in ("SELL", "TRIM") and rec_qty > 0:
            est_amt = rec_qty * ltp
            short_lbl = "Kite " if "zerodha" in brk.lower() else "ICICI "
            trade_badge = _badge_for_action(
                q_kind,
                f"{'SELL' if q_kind == 'SELL' else 'TRIM'} {rec_qty}/{qty_held} ({_inr(est_amt)})",
            )
            exec_btns = _broker_action_buttons(
                brk, sym, "SELL", rec_qty, ltp, label=short_lbl + f"{q_kind} {rec_qty}"
            )
        elif q_kind == "VERIFY":
            trade_badge = _badge_for_action("TRIM", f"VERIFY DATA ({qty_held} sh)")
            exec_btns = ""
        else:
            trade_badge = _badge_for_action("HOLD", f"NO SELL — HOLD ({qty_held} sh)")
            exec_btns = ""

        latest_d = latest_decisions.get(sym)
        dec_status_html = (
            f'<div id="dec-status-{_e(sym)}" class="muted" style="margin-top:6px;font-size:11.5px">'
            f'<span class="badge badge-hold">{_e(latest_d.get("decision"))}</span> '
            f'{_e(latest_d.get("as_of"))}</div>'
            if latest_d else f'<div id="dec-status-{_e(sym)}" class="muted" style="margin-top:6px;font-size:11.5px"></div>'
        )
        dec_qty = rec_qty if rec_qty > 0 else qty_held
        dec_btns = (
            f'<div class="action-btns" style="margin-top:6px">'
            f'<button type="button" class="btn-xs btn-copy" onclick="recordDecision({_e(json.dumps(sym))}, \'APPROVED\', {_e(json.dumps(q_call))}, {q_score if q_score is not None else "null"}, {cov_pct if cov_pct is not None else "null"}, {ltp:.2f}, {dec_qty}, {_e(json.dumps(b_short))})">Approve</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="recordDecision({_e(json.dumps(sym))}, \'EXECUTED\', {_e(json.dumps(q_call))}, {q_score if q_score is not None else "null"}, {cov_pct if cov_pct is not None else "null"}, {ltp:.2f}, {dec_qty}, {_e(json.dumps(b_short))})">Executed</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="recordDecision({_e(json.dumps(sym))}, \'DEFERRED\', {_e(json.dumps(q_call))}, {q_score if q_score is not None else "null"}, {cov_pct if cov_pct is not None else "null"}, {ltp:.2f}, {dec_qty}, {_e(json.dumps(b_short))})">Defer</button>'
            f'</div>'
        )

        is_mismatch = "1" if c_kind in ("HEDGED_RESOLVED", "QUANT_OVERRIDE", "QUANT_OVERRIDE_HOLD", "CORE_CONFLICT") else "0"
        ai_sym_html = _render_stock_title(
            sym,
            company_name=hold_info.get("company_name", ""),
            broker_symbol=hold_info.get("broker_symbol", ""),
            isin=hold_info.get("isin", ""),
            extra_codes=hold_info.get("broker_codes_str", ""),
            broker=hold_info.get("broker", ""),
            subtitle=p["act"],
        )
        ai_s_blob = _stock_search_blob(
            sym,
            hold_info.get("company_name", ""),
            hold_info.get("broker_symbol", ""),
            hold_info.get("isin", ""),
            hold_info.get("broker_codes_str", ""),
        )
        prompt_js_sym = _e(json.dumps(sym))
        rows_html.append(
            f'<tr class="ai-row" data-symbol="{_e(sym)}" data-search="{_e(ai_s_blob)}" data-fresh="{freshness_state}" '
            f'data-qkind="{_e(q_kind)}" data-mismatch="{is_mismatch}">'
            f'<td>{ai_sym_html}</td>'
            f'<td class="sig">{_render_signal_pills(sym, p["act"], p["sig_sum"])}</td>'
            f'<td class="ai-quant-col">{quant_box}{v_html}</td>'
            f'<td>{hold_meta}{trade_badge}{exec_btns}{dec_btns}{dec_status_html}'
            f'<div class="action-btns" style="margin-top:8px">'
            f'<button type="button" class="btn-xs btn-coin" onclick="runAiVerify(\'{_e(sym)}\', true, this)">{"Re-validate" if v else "Run AI Verify"}</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="copyAiPrompt({prompt_js_sym})">Copy Prompt</button>'
            f'</div></td>'
            f'</tr>'
        )

    stale_banner = ""
    if stale_cnt > 0:
        stale_banner = (
            f'<div class="alert-item alert-warn" style="margin-bottom:16px">'
            f'<strong>Staleness Reminder (&gt; 1 Week Old):</strong> {stale_cnt} verification result(s) are more than 7 days old. '
            f'Click <strong>Re-validate All Stale (&gt;7d)</strong> before placing exit orders so quarterly results and recent NSE filings are fresh.'
            f'</div>'
        )

    out_sum = st.get("outcome_summary") or {}
    out_summary_line = (
        f"Avoided Loss: {out_sum.get('avoided_loss_count', 0)} · "
        f"Validated Hold: {out_sum.get('validated_hold_count', 0)} · "
        f"False SELL Risk: {out_sum.get('false_sell_risk_count', 0)}"
    )
    dec_id_map = {str(p.get("symbol") or ""): (p.get("holding") or {}) for p in pre_exit_list}
    dec_rows_list = []
    for d in reversed(dec_hist[-30:]):
        dsym = str(d.get("symbol") or "")
        dh = dec_id_map.get(dsym) or {}
        dsym_html = _render_stock_title(
            dsym,
            company_name=dh.get("company_name", ""),
            broker_symbol=dh.get("broker_symbol", ""),
            isin=dh.get("isin", ""),
            extra_codes=dh.get("broker_codes_str", ""),
            broker=dh.get("broker", ""),
        )
        dec_rows_list.append(
            f'<tr><td>{_e(d.get("as_of"))}</td><td>{dsym_html}</td>'
            f'<td>{_badge_for_action("HOLD" if d.get("decision") == "APPROVED" else "SELL" if d.get("decision") == "EXECUTED" else "TRIM", d.get("decision"))}</td>'
            f'<td>{_e(d.get("call"))}</td><td>{_e(d.get("score"))} / {_e(d.get("coverage_pct"))}%</td>'
            f'<td class="num">{_inr(d.get("price", 0))}</td>'
            f'<td class="num">{_inr(d.get("current_price", d.get("price", 0)))}</td>'
            f'<td class="num {_e(d.get("outcome_cls", ""))}">{_e(d.get("outcome_verdict", "-"))}</td>'
            f'<td class="num">{_e(d.get("qty", 0))}</td><td>{_e(d.get("tax_bucket"))}</td></tr>'
        )
    dec_rows_html = "".join(dec_rows_list) or '<tr><td colspan="10" class="muted">No decisions recorded yet. Click Approve, Executed, or Defer on any row above.</td></tr>'
    llm_opts_html = _render_llm_selector_options(data.get("llm"))
    prompt_map = {str(p.get("symbol") or ""): str(p.get("prompt") or "") for p in pre_exit_list}

    body = f"""
    <script id="ai-prompts-map" type="application/json">{_json_script_safe(prompt_map)}</script>
    <div class="page-header">
      <div>
        <h1 class="page-title">4. Pre-Exit AI Verification Results (IPS [1.3.D])</h1>
        <p class="page-sub">Quantitative 0–100 IPS scorecard resolves mixed/hedged AI responses into clear <strong>EXECUTE SELL</strong>, <strong>PART-TRIM</strong>, or <strong>HOLD</strong> actions with direct execution.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <label class="muted" style="font-size:12px;display:flex;align-items:center;gap:6px">
          <span>LLM:</span>
          <select id="ai-llm-select" class="input-sm" onchange="localStorage.setItem('pa_llm_choice', this.value)">
            {llm_opts_html}
          </select>
        </label>
        <a href="/settings#llm-providers" class="btn btn-outline">Configure LLMs ↗</a>
        <a href="/stocks" class="btn btn-outline">← Back to Stocks &amp; Brokers</a>
        <button type="button" class="btn btn-dark" onclick="verifyBatch('STALE')">Re-validate All Stale (&gt;7d)</button>
        <button type="button" class="btn btn-primary" onclick="verifyBatch('PENDING')">Verify Pending</button>
      </div>
    </div>

    <section class="kpi-grid-ai">
      <button type="button" class="kpi-card kpi-tile active" data-fkey="ALL" style="text-align:left" onclick="setAiFilterByKey('ALL')">
        <div class="tile-head"><span class="kpi-label">All</span><span class="tile-arrow">Active</span></div>
        <div class="kpi-val">{len(pre_exit_list)}</div>
        <div class="kpi-note">Total audit stocks</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="SELL" style="text-align:left" onclick="setAiFilterByKey('SELL')">
        <div class="tile-head"><span class="kpi-label">Execute SELL</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val neg">{sell_cnt}</div>
        <div class="kpi-note">Score &lt; 40 / Deteriorating</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="TRIM" style="text-align:left" onclick="setAiFilterByKey('TRIM')">
        <div class="tile-head"><span class="kpi-label">Trim / Review</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val">{trim_cnt}</div>
        <div class="kpi-note">Peak trim / Borderline</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="VERIFY" style="text-align:left" onclick="setAiFilterByKey('VERIFY')">
        <div class="tile-head"><span class="kpi-label">Verify (&lt;55%)</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val">{verify_cnt}</div>
        <div class="kpi-note">Blocked from false SELL</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="HOLD" style="text-align:left" onclick="setAiFilterByKey('HOLD')">
        <div class="tile-head"><span class="kpi-label">Hold</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val pos">{hold_cnt}</div>
        <div class="kpi-note">Quality gates intact</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="MISMATCH" style="text-align:left" onclick="setAiFilterByKey('MISMATCH')">
        <div class="tile-head"><span class="kpi-label">AI Conflicts</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val">{hedged_cnt}</div>
        <div class="kpi-note">Resolved quantitatively</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="FRESH" style="text-align:left" onclick="setAiFilterByKey('FRESH')">
        <div class="tile-head"><span class="kpi-label">Fresh &le;7d</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val pos">{fresh_cnt}</div>
        <div class="kpi-note">Current snapshot</div>
      </button>
      <button type="button" class="kpi-card kpi-tile" data-fkey="STALE_PENDING" style="text-align:left" onclick="setAiFilterByKey('STALE_PENDING')">
        <div class="tile-head"><span class="kpi-label">Stale / Pend</span><span class="tile-arrow">Filter</span></div>
        <div class="kpi-val {'neg' if stale_cnt > 0 else ''}">{stale_cnt} / {pending_cnt}</div>
        <div class="kpi-note">&gt;7d / Pending AI</div>
      </button>
      <div class="kpi-card kpi-search-tile" style="display:flex;flex-direction:column;justify-content:space-between">
        <div class="tile-head"><span class="kpi-label">Search Stock</span><span class="tile-arrow">Live</span></div>
        <input id="ai-sym-search" class="input-sm" style="width:100%;min-width:0;margin-top:6px" type="search" placeholder="Symbol, company, ISIN..." oninput="applyAiFilters()">
        <div class="kpi-note">Instant table filter</div>
      </div>
    </section>

    {stale_banner}

    <section class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol</th><th>Signals</th><th>Quantitative IPS Scorecard &amp; Timestamped AI Verification</th><th>Evaluated Action &amp; Broker Execute</th></tr></thead>
          <tbody>{''.join(rows_html)}</tbody>
        </table>
      </div>
    </section>

    <details class="card">
      <summary style="cursor:pointer;font-weight:600">Decision History &amp; Post-Call Outcome Tracker ({len(dec_hist)} logged · {_e(out_summary_line)})</summary>
      <div class="table-wrap" style="margin-top:12px">
        <table>
          <thead><tr><th>Timestamp</th><th>Symbol</th><th>Decision</th><th>Call</th><th>Score / Cov</th><th class="num">Call Price</th><th class="num">Current</th><th class="num">Outcome</th><th class="num">Qty</th><th>Account</th></tr></thead>
          <tbody>{dec_rows_html}</tbody>
        </table>
      </div>
    </details>
    """

    extra_js = r"""
    window.__aiFilter = 'ALL';

    function setAiFilter(state, btn) {
      window.__aiFilter = state;
      document.querySelectorAll('.kpi-grid-ai .kpi-tile').forEach(b => {
        const isMatch = b.dataset.fkey === state;
        b.classList.toggle('active', isMatch);
        const arr = b.querySelector('.tile-arrow');
        if (arr) arr.textContent = isMatch ? 'Active' : 'Filter';
      });
      applyAiFilters();
    }

    function setAiFilterByKey(state) {
      const next = (window.__aiFilter === state && state !== 'ALL') ? 'ALL' : state;
      const btn = document.querySelector(`.kpi-grid-ai .kpi-tile[data-fkey="${next}"]`);
      setAiFilter(next, btn);
    }

    document.addEventListener('DOMContentLoaded', () => {
      const llmSel = document.getElementById('ai-llm-select');
      const savedLlm = localStorage.getItem('pa_llm_choice');
      if (llmSel && savedLlm) {
        const opt = Array.from(llmSel.options).find(o => o.value === savedLlm && !o.disabled);
        if (opt) llmSel.value = savedLlm;
      }
      const params = new URLSearchParams(window.location.search);
      const qf = (params.get('filter') || '').trim().toUpperCase();
      if (qf) {
        const mapped = (qf === 'STALE' || qf === 'PENDING') ? 'STALE_PENDING' : qf;
        if (document.querySelector(`.kpi-grid-ai .kpi-tile[data-fkey="${mapped}"]`) || qf === 'STALE' || qf === 'PENDING') {
          const btn = document.querySelector(`.kpi-grid-ai .kpi-tile[data-fkey="${mapped}"]`);
          setAiFilter(qf, btn);
        }
      }
      const qsym = (params.get('symbol') || '').trim().toUpperCase();
      if (qsym) {
        const sbox = document.getElementById('ai-sym-search');
        if (sbox) { sbox.value = qsym; applyAiFilters(); }
      }
    });

    function applyAiFilters() {
      const q = (document.getElementById('ai-sym-search')?.value || '').trim().toUpperCase();
      document.querySelectorAll('tr.ai-row').forEach(row => {
        const hay = (row.dataset.search || row.dataset.symbol || '').toUpperCase();
        const st = row.dataset.fresh || 'PENDING';
        const qkind = row.dataset.qkind || '';
        const mismatch = row.dataset.mismatch || '0';
        const f = window.__aiFilter;
        let matchSt = false;
        if (f === 'ALL') matchSt = true;
        else if (f === 'SELL' || f === 'TRIM' || f === 'VERIFY' || f === 'HOLD') matchSt = (qkind === f);
        else if (f === 'MISMATCH') matchSt = (mismatch === '1');
        else if (f === 'STALE_PENDING') matchSt = (st === 'STALE' || st === 'PENDING');
        else matchSt = (st === f);
        const matchQ = !q || hay.includes(q);
        row.style.display = (matchSt && matchQ) ? '' : 'none';
      });
    }

    async function runAiVerify(symbol, force, btn) {
      const box = document.getElementById('ai-res-' + symbol);
      const row = box ? box.closest('tr.ai-row') : null;
      const origTxt = btn ? btn.textContent : '';
      const llmSel = document.getElementById('ai-llm-select');
      const rawChoice = llmSel ? String(llmSel.value || '') : '';
      const parts = rawChoice.split('::');
      const provider = parts[0] || '';
      const model = parts.slice(1).join('::') || '';
      const chosenLbl = (llmSel && llmSel.selectedOptions && llmSel.selectedOptions[0]) ? llmSel.selectedOptions[0].textContent : 'AI';
      if (btn) { btn.disabled = true; btn.textContent = 'Running...'; }
      if (box) { box.className = 'sig-explain-box'; box.textContent = 'Calling ' + chosenLbl + ' + Screener Quarters + NSE Filings for ' + symbol + '...'; }
      try {
        const res = await fetch('/api/verify-exit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ symbol, force: Boolean(force), provider: provider || null, model: model || null }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || 'Verification failed');
        if (row) row.dataset.fresh = 'FRESH';
        if (box) {
          const tools = (data.tools_used || []).join(', ');
          const givenAt = data.verified_at || data.as_of || '';
          const ageLbl = data.age_label || 'Just now';
          box.className = 'sig-explain-box focused';
          box.innerHTML =
            `<details class="ai-details">` +
            `<summary><span><strong>${_escHtml(data.engine || 'ai')}</strong> · Given: <strong>${_escHtml(givenAt)}</strong> ` +
            `<span class="badge badge-hold">Fresh (${_escHtml(ageLbl)})</span></span></summary>` +
            `<div class="muted" style="font-size:11px;margin-top:6px">Tools: ${_escHtml(tools)}</div>` +
            `<div class="ai-answer-body">${_escHtml(data.answer || '')}</div>` +
            `</details>`;
        }
        if (btn) btn.textContent = 'Re-validate';
        showToast('Verified ' + symbol + ' via ' + (data.engine || 'AI'));
      } catch (err) {
        if (box) { box.className = 'alert-item alert-crit'; box.textContent = 'AI Verify error: ' + err.message; }
        showToast('AI Verify error: ' + err.message, 5000);
        if (btn) btn.textContent = origTxt || 'Run AI Verify';
      } finally {
        if (btn) btn.disabled = false;
      }
    }

    function copyAiPrompt(symbol) {
      try {
        const el = document.getElementById('ai-prompts-map');
        const map = JSON.parse((el && el.textContent) || '{}');
        const promptTxt = map[symbol] || '';
        if (!promptTxt) {
          showToast('Prompt unavailable for ' + symbol);
          return;
        }
        copyText(promptTxt, 'Copied 1.3.D prompt for ' + symbol);
      } catch (err) {
        showToast('Copy error: ' + err.message);
      }
    }

    async function verifyBatch(targetState) {
      const rows = Array.from(document.querySelectorAll(`tr.ai-row[data-fresh="${targetState}"]`));
      if (!rows.length) {
        showToast('No ' + targetState.toLowerCase() + ' stocks to verify.');
        return;
      }
      showToast('Running sequential verification for ' + rows.length + ' stock(s)...', 8000);
      for (let i = 0; i < rows.length; i++) {
        const sym = rows[i].dataset.symbol;
        const btn = rows[i].querySelector('button.btn-coin');
        if (sym) await runAiVerify(sym, true, btn);
        if (i < rows.length - 1) await new Promise(r => setTimeout(r, 1100));
      }
      showToast('Batch verification finished.');
    }

    async function recordDecision(symbol, decision, call, score, coveragePct, price, qty, taxBucket) {
      try {
        const res = await fetch('/api/decision', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            symbol,
            decision,
            call,
            score,
            coverage_pct: coveragePct,
            price,
            qty,
            tax_bucket: taxBucket,
          }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Save failed');
        const el = document.getElementById('dec-status-' + symbol);
        if (el) {
          el.innerHTML = `<span class="badge badge-hold">${_escHtml(out.entry.decision)}</span> ${_escHtml(out.entry.as_of)}`;
        }
        showToast('Logged ' + decision + ' for ' + symbol);
      } catch (err) {
        showToast('Decision log error: ' + err.message, 5000);
      }
    }
    """
    return _render_shell("AI Exit Audit (1.3.D)", "ai", ref_date, body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def _build_etf_audit_rows(pa: dict) -> str:
    """Render standardized Demat ETF liquidity & execution guidance rows with broker badges."""
    etf_rows_list = []
    for etf in (pa.get("etf_checks") or []):
        inav_str = f"Rs. {etf['inav']:,.2f}" if etf.get("inav") else "Click Refresh"
        prem_str = f"{etf['premium_pct']:+.2f}%" if etf.get("premium_pct") is not None else "-"
        spr_str = f"{etf['spread_pct']:.3f}%" if etf.get("spread_pct") is not None else "-"
        badge_cls = "badge-trim" if "WIDE" in etf["status"] else "badge-hold"
        ebrk = str(etf.get("broker") or "Zerodha")
        ebrk_grp = _broker_group(ebrk)
        eb_short = str(etf.get("b_short") or "")
        bsym = str(etf.get("broker_symbol") or etf["symbol"]).strip().upper()
        full_nm = str(etf.get("name") or "").strip()
        qty_v = float(etf.get("qty") or 0.0)
        name_note = f'<div class="muted">{_e(full_nm)}</div>' if full_nm and full_nm.upper() != etf["symbol"] else ""
        bsym_pill = (
            f' <span class="code-pill">{("ICICI" if ebrk_grp == "ICICI Direct" else "Kite")}: {_e(bsym)}</span>'
            if bsym and bsym != etf["symbol"] else ""
        )
        qty_note = f'<div class="muted">{qty_v:g} units</div>' if qty_v > 0 else ""
        search_etf = f'{etf["symbol"]} {full_nm} {bsym} {ebrk}'.strip()
        act_txt = str(etf.get("execution_action") or etf["status"])
        etf_rows_list.append(
            f'<tr class="etf-audit-row" data-name="{_e(search_etf)}" data-broker="{_e(ebrk_grp)}">'
            f'<td><div><strong>{_e(etf["symbol"])}</strong>{bsym_pill}</div>{name_note}<div class="muted">{_e(etf["asset_class"])}</div></td>'
            f'<td>{_render_broker_badge(ebrk, eb_short)}{qty_note}</td>'
            f'<td class="num">{_inr(etf["val"])}</td>'
            f'<td class="num">Rs. {etf["ltp"]:,.2f}</td>'
            f'<td class="num">{_e(inav_str)}</td>'
            f'<td class="num">{_e(prem_str)}</td>'
            f'<td class="num">{_e(spr_str)}</td>'
            f'<td><div><span class="badge {badge_cls}">{_e(act_txt)}</span></div>'
            f'<div class="muted" style="margin-top:3px">{_e(etf["status"])}</div>'
            f'<div class="action-btns"><a class="btn-xs btn-copy" href="https://www.nseindia.com/get-quotes/equity?symbol={_e(etf["symbol"])}" target="_blank" rel="noopener">NSE iNAV ↗</a></div></td>'
            f'</tr>'
        )
    etf_rows_html = "".join(etf_rows_list)
    if etf_rows_html:
        etf_rows_html += (
            '<tr id="etf-empty-row" style="display:none"><td colspan="8">'
            '<div class="alert-item" style="margin:4px 0">No matching Demat ETFs for the active Broker filter. '
            '<button type="button" class="btn-xs btn-copy" onclick="filterDematEtfs(\'ALL\')" style="margin-left:8px">Show All</button></div>'
            '</td></tr>'
        )
    else:
        etf_rows_html = '<tr><td colspan="8" class="muted">No demat Equity/Gold ETFs found.</td></tr>'
    return etf_rows_html


def _build_existing_sip_rows(sip_plan: dict) -> tuple[str, dict]:
    """Render C. Existing Stock & Mutual Fund SIP Audit rows plus summary counts."""
    exist_sip_rows_list = []
    for ss in (sip_plan.get("existing_stock_sips") or []):
        sk = ss["sip_kind"]
        est_mo = float(ss.get("est_monthly_rs") or 0.0)
        est_qty = int(ss.get("est_monthly_qty") or 0)
        ltp_s = f"LTP Rs. {ss['ltp']:,.2f}" if ss.get("ltp") else "-"
        outlay_s = (
            f"~{_inr(est_mo)}/mo (~{est_qty} sh)"
            if est_mo > 0 else (f"~{est_qty} sh/mo" if est_qty > 0 else "-")
        )
        cad_s = f"{ss['buy_months_1y']} buy-mo/1y · Last {ss['last_buy']}" if ss.get("buy_months_1y") else "Core / ETF Holding"
        exist_sip_rows_list.append(
            f'<tr class="exist-sip-row" data-sipkind="{_e(sk)}" data-asset="STOCK">'
            f'<td><strong>{_e(ss["symbol"])}</strong> <span class="badge badge-neutral">Stock SIP</span><div class="muted">{_e(ss["company_name"])} · {_e(ss["broker"])} · {_e(cad_s)}</div></td>'
            f'<td class="num">{_e(ltp_s)}</td>'
            f'<td class="num">{_e(outlay_s)}</td>'
            f'<td>{_render_sip_badge(sk, ss["sip_call"], ss["sip_reason"])}'
            f'<div class="muted">{_e(ss["sip_reason"])}</div></td>'
            f'</tr>'
        )
    for ms in (sip_plan.get("existing_mf_sips") or []):
        sk = ms["sip_kind"]
        nav_s = f"NAV Rs. {ms['cur_nav']:,.2f}" if ms.get("cur_nav") else "-"
        exist_sip_rows_list.append(
            f'<tr class="exist-sip-row" data-sipkind="{_e(sk)}" data-asset="MF">'
            f'<td><strong>{_e(ms["name"])}</strong> {_render_broker_badge(ms["broker"], ms.get("b_short", ""))}<div class="muted">{_e(ms["plan_type"])} MF · Val {_inr(ms["value"])} · {_e(ms.get("varsity_call", ""))}</div></td>'
            f'<td class="num">{_e(nav_s)}</td>'
            f'<td class="num">{_inr(ms["value"])} held</td>'
            f'<td>{_badge_for_action("INVEST" if sk == "CONTINUE" else ("HOLD" if sk == "HOLD" else "SELL"), ms["sip_call"])}'
            f'<div class="muted" style="margin-top:4px">{_e(ms["reason"])}</div></td>'
            f'</tr>'
        )
    if exist_sip_rows_list:
        exist_sip_rows_list.append(
            '<tr id="c3-empty-row" style="display:none"><td colspan="4">'
            '<div class="alert-item" style="margin:4px 0">No existing Stock/MF SIPs match this filter. '
            '<button type="button" class="btn-xs btn-copy" onclick="openC3SipFilter(\'ALL\')" style="margin-left:8px">Show All</button></div>'
            '</td></tr>'
        )
    html = "".join(exist_sip_rows_list) or '<tr><td colspan="4" class="muted">No existing Stock or Mutual Fund SIPs detected.</td></tr>'
    stock_sips_all = sip_plan.get("existing_stock_sips") or []
    mf_sips_all = sip_plan.get("existing_mf_sips") or []
    stop_stock_cnt = sum(1 for x in stock_sips_all if x["sip_kind"] == "STOP")
    pause_stock_cnt = sum(1 for x in stock_sips_all if x["sip_kind"] == "PAUSE")
    stop_all_cnt = stop_stock_cnt + sum(1 for x in mf_sips_all if x["sip_kind"] == "STOP")
    counts = {
        "stock_cnt": len(stock_sips_all),
        "mf_cnt": len(mf_sips_all),
        "stop_stock_cnt": stop_stock_cnt,
        "pause_stock_cnt": pause_stock_cnt,
        "stop_pause_stock_cnt": stop_stock_cnt + pause_stock_cnt,
        "stop_all_cnt": stop_all_cnt,
        "stop_pause_all_cnt": stop_all_cnt + pause_stock_cnt,
        "cont_stock_cnt": sum(1 for x in stock_sips_all if x["sip_kind"] == "CONTINUE"),
        "cont_mf_cnt": sum(1 for x in mf_sips_all if x["sip_kind"] == "CONTINUE"),
        "freed_sip_rs": float(sip_plan.get("freed_stock_sip_amt") or 0.0),
    }
    return html, counts


def render_mutual_funds_page(data: dict) -> str:
    """Page 3: Mutual Funds Switches, Passive Core Upgrades, FD vs MF & Tax Playbook."""
    mf = data["mutual_funds"]
    cons_mfs = mf.get("consolidated_mfs") or []
    cons_by_name = {str(c["name"]).strip().upper(): c for c in cons_mfs}
    tax_anchor_by_name: dict[str, tuple[str, str]] = {}
    for x in mf["loss_exits"]:
        tax_anchor_by_name[str(x["name"]).strip().upper()] = ("#mf-study-b1", "B.1")
    for x in mf["equity_switches"]:
        tax_anchor_by_name[str(x["name"]).strip().upper()] = ("#mf-study-b2", "B.2")
    for x in mf["debt_regular"]:
        tax_anchor_by_name[str(x["name"]).strip().upper()] = ("#mf-study-b3", "B.3")
    for x in mf["direct_mfs"]:
        tax_anchor_by_name[str(x["name"]).strip().upper()] = ("#mf-study-b4", "B.4")

    loss_rows = "".join(
        f'<tr class="mf-sub-row" data-name="{_e(x["name"])}" data-broker="{_e(_broker_group(x.get("broker", "ICICI Direct")))}">'
        f'<td><strong>{_e(x["name"])}</strong><div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{_render_broker_badge(x.get("broker", "ICICI Direct"), x.get("b_short", ""))}<span class="muted">{_e(x.get("strategy_layer", ""))} &rarr; <strong>{_e(x.get("switch_target", "Direct Growth"))}</strong></span></div></td>'
        f'<td class="num">{x["units"]:,.3f}</td>'
        f'<td class="num">{x["cur_nav"]:.3f}</td>'
        f'<td class="num">{_inr(x["value"])}</td>'
        f'<td class="num neg">{_inr(x["pnl"], True)}</td>'
        f'<td class="num"><strong>{x["switch_units"]:,.3f} (ALL)</strong></td>'
        f'<td>{_badge_for_action("SELL", "EXIT ALL (0 TAX)")}'
        f'<div class="muted" style="margin-top:4px">Saves ~{_inr(x["annual_trail_fee"])}/yr trail</div>'
        f'<div class="action-btns">'
        f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(x["name"]))}, \'{x["switch_units"]:.3f}\')">Switch in ICICI Direct</button>'
        f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(x["name"]))}, \'Reinvest in Coin Direct\')">Buy Direct in Coin</button>'
        f'</div></td>'
        f'</tr>'
        for x in mf["loss_exits"]
    ) or '<tr><td colspan="7" class="muted">No loss-making Regular MFs found.</td></tr>'

    eq_sw_rows = ""
    for x in mf["equity_switches"]:
        is_now = x["switch_units"] > 0
        status_badge = _badge_for_action("INVEST" if is_now else "HOLD", x["status"])
        if is_now:
            btns = (
                f'<div class="action-btns">'
                f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(x["name"]))}, \'{x["switch_units"]:.3f}\')">Switch {x["switch_units"]:,.3f} ICICI</button>'
                f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(x["name"]))}, \'Buy Direct in Zerodha Coin\')">Coin Direct</button>'
                f'</div>'
            )
        else:
            btns = '<div class="muted" style="margin-top:4px">LTCG budget used — switch next FY (Apr 1).</div>'
        eq_sw_rows += (
            f'<tr class="mf-sub-row" data-name="{_e(x["name"])}" data-broker="{_e(_broker_group(x.get("broker", "ICICI Direct")))}">'
            f'<td><strong>{_e(x["name"])}</strong><div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{_render_broker_badge(x.get("broker", "ICICI Direct"), x.get("b_short", ""))}<span class="muted">{_e(x.get("strategy_layer", ""))} &rarr; <strong>{_e(x.get("switch_target", "Direct Growth"))}</strong></span></div></td>'
            f'<td class="num">{x["units"]:,.3f}</td>'
            f'<td class="num">{_inr(x["value"])}</td>'
            f'<td class="num pos">{_inr(x["pnl"], True)}</td>'
            f'<td class="num"><strong>{x["switch_units"]:,.3f}</strong></td>'
            f'<td class="num">{_inr(x["switch_value"])}</td>'
            f'<td class="num">{_inr(x["est_gain"])}</td>'
            f'<td>{status_badge}{btns}</td>'
            f'</tr>'
        )
    if not eq_sw_rows:
        eq_sw_rows = '<tr><td colspan="8" class="muted">No gain-making Regular Equity/Hybrid MFs found.</td></tr>'

    debt_hold_lbl = f"HOLD ({mf['tax_slab_pct']}% SLAB)"
    debt_rows = "".join(
        f'<tr class="mf-sub-row" data-name="{_e(x["name"])}" data-broker="{_e(_broker_group(x.get("broker", "ICICI Direct")))}">'
        f'<td><strong>{_e(x["name"])}</strong><div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{_render_broker_badge(x.get("broker", "ICICI Direct"), x.get("b_short", ""))}<span class="muted">{_e(x.get("strategy_layer", ""))} &rarr; <strong>{_e(x.get("switch_target", "Direct Growth"))}</strong></span></div></td>'
        f'<td class="num">{x["units"]:,.3f}</td>'
        f'<td class="num">{_inr(x["value"])}</td>'
        f'<td class="num {"pos" if x["pnl"] >= 0 else "neg"}">{_inr(x["pnl"], True)}</td>'
        f'<td>{mf["tax_slab_pct"]}% slab on redemption<div class="muted">~{_inr(x["annual_trail_fee"])}/yr trail</div></td>'
        f'<td>{_badge_for_action("HOLD", debt_hold_lbl)}'
        f'<div class="muted" style="margin-top:4px">Keep unless shifting idle cash to Arbitrage MF.</div>'
        f'<div class="action-btns">'
        f'<a href="#mf-fd-vs-mf" class="btn-xs btn-copy">Compare Arbitrage (D) ↘</a>'
        f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(x["name"]))}, \'{x["units"]:.3f}\')">Redeem in ICICI Direct</button>'
        f'</div></td>'
        f'</tr>'
        for x in mf["debt_regular"]
    ) or '<tr><td colspan="6" class="muted">No Debt Regular MFs found.</td></tr>'

    dir_rows_list = []
    for x in mf["direct_mfs"]:
        c_match = cons_by_name.get(str(x["name"]).strip().upper()) or {}
        d_kind = str(c_match.get("final_kind") or "HOLD")
        d_badge_act = "INVEST" if d_kind == "BUY" else d_kind
        d_call = str(c_match.get("final_call") or "HOLD DIRECT (ZERO TRAIL)")
        d_score = c_match.get("quant_score")
        d_lbl = f"{d_call} ({d_score}/100)" if d_score is not None else d_call
        d_reason = str(c_match.get("final_reason") or "Zero distributor commission.")
        dir_rows_list.append(
            f'<tr class="mf-sub-row" data-name="{_e(x["name"])}" data-broker="{_e(_broker_group(x.get("broker", "Zerodha")))}">'
            f'<td><strong>{_e(x["name"])}</strong><div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{_render_broker_badge(x.get("broker", "Zerodha"), x.get("b_short", ""))}<span class="muted">{_e(x["asset_class"])}</span></div></td>'
            f'<td class="num">{x["units"]:,.3f}</td>'
            f'<td class="num">{_inr(x["value"])}</td>'
            f'<td class="num {"pos" if x["pnl"] >= 0 else "neg"}">{_inr(x["pnl"], True)}</td>'
            f'<td><span class="pos">0% Trail</span><div class="muted">Direct Plan</div></td>'
            f'<td>{_badge_for_action(d_badge_act, d_lbl)}'
            f'<div class="muted" style="margin-top:4px">{_e(d_reason)}</div>'
            f'<div class="action-btns">'
            f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(x["name"]))}, \'SIP / Top-up in Coin\')">Open / SIP in Coin ↗</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="openMfStudyDetail(\'varsity\', {_e(json.dumps(x["name"]))})">Varsity Metrics ↘</button>'
            f'</div></td>'
            f'</tr>'
        )
    dir_rows = "".join(dir_rows_list) or '<tr><td colspan="6" class="muted">No Direct Plan MFs found.</td></tr>'

    varsity_rows_list = []
    for m in mf["varsity_rows"]:
        r3_med = f"{m['roll_3y_med']:.1f}%" if m.get("roll_3y_med") is not None else "N/A"
        r3_min = f"({m['roll_3y_min']:.1f}%)" if m.get("roll_3y_min") is not None else ""
        r5_med = f"{m['roll_5y_med']:.1f}%" if m.get("roll_5y_med") is not None else "N/A"
        sd = f"{m['std_dev_pct']:.1f}%" if m.get("std_dev_pct") is not None else "N/A"
        sh = f"{m['sharpe']:.2f}" if m.get("sharpe") is not None else "N/A"
        so = f"{m['sortino']:.2f}" if m.get("sortino") is not None else "N/A"
        cap = (
            f"{m['up_capture']:.0f}% / {m['down_capture']:.0f}%"
            if m.get("up_capture") is not None and m.get("down_capture") is not None else "-"
        )
        td_s = f"{m['tracking_diff_pct']:+.2f}%" if m.get("tracking_diff_pct") is not None else "-"
        te_s = f"{m['tracking_error_pct']:.2f}%" if m.get("tracking_error_pct") is not None else "-"
        diff_te = f"{td_s} / {te_s}" if (td_s != "-" or te_s != "-") else "-"
        v_anc, v_sub = tax_anchor_by_name.get(str(m["name"]).strip().upper(), ("#mf-study-1", "B.1–B.4"))
        v_brk = str(m.get("broker") or ("Zerodha" if m.get("plan_type") == "Direct" else "ICICI Direct"))
        varsity_rows_list.append(
            f'<tr class="mf-sub-row" data-name="{_e(m["name"])}" data-broker="{_e(_broker_group(v_brk))}">'
            f'<td><strong>{_e(m["name"])}</strong><div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">{_render_broker_badge(v_brk, m.get("b_short", ""))}<span class="muted">{_e(m.get("strategy_layer", ""))}</span></div></td>'
            f'<td><span class="badge {"badge-hold" if m.get("plan_type") == "Direct" else "badge-trim"}">{_e(m.get("plan_type", ""))}</span></td>'
            f'<td class="num">{_e(r3_med)} <span class="muted">{_e(r3_min)}</span></td>'
            f'<td class="num">{_e(r5_med)}</td>'
            f'<td class="num">{_e(sd)}</td>'
            f'<td class="num">{_e(sh)}</td>'
            f'<td class="num">{_e(so)}</td>'
            f'<td class="num">{_e(cap)}</td>'
            f'<td class="num">{_e(diff_te)}</td>'
            f'<td>{_badge_for_verdict(m.get("verdict", "N/A"))}'
            f'<div class="action-btns"><button type="button" class="btn-xs btn-copy" onclick="openMfStudyDetail(\'tax\', {_e(json.dumps(m["name"]))}, {_e(json.dumps(v_anc))})">Go to Tax/Switch ({_e(v_sub)}) ↗</button></div></td>'
            f'</tr>'
        )
    varsity_rows = "".join(varsity_rows_list) or '<tr><td colspan="10" class="muted">No Varsity risk metrics cached yet. Click Refresh Live Prices to fetch AMFI/NSE NAV history.</td></tr>'

    pa = mf.get("passive_audit") or {}

    upgrade_rows_list = []
    for ua in (pa.get("upgrade_actions") or []):
        is_now = bool(ua.get("is_immediate"))
        u_badge = _badge_for_action("SELL" if is_now else "TRIM", ua["timing"])
        amt_show = ua["switch_val"] if ua["switch_units"] > 0 else ua["total_val"]
        qty_info = (
            f"Switch <strong>{ua['switch_units']:,.1f}u</strong> ({_inr(amt_show)})"
            if ua["switch_units"] > 0
            else f"Full Value <strong>{_inr(ua['total_val'])}</strong> (next FY)"
        )
        t_px_v = float(ua.get("target_price") or 0.0)
        t_qty_v = int(ua.get("est_target_qty") or 0)
        tgt_sub = (
            f"At LTP Rs. {t_px_v:,.2f} → ~{t_qty_v:,d} sh ({ua['target_symbol']})"
            if t_px_v > 0 and t_qty_v > 0 else _e(ua.get("reason", ""))
        )
        if is_now:
            sw_q = ua["switch_units"] if ua["switch_units"] > 0 else 0.0
            if ua.get("target_kind") == "ETF" and t_px_v > 0 and t_qty_v > 0:
                buy_t_btn = _broker_action_buttons("Zerodha", ua["target_symbol"], "BUY", t_qty_v, t_px_v, label=f"Kite BUY {t_qty_v} {ua['target_symbol']}")
            else:
                buy_t_btn = f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(ua["target_instrument"]))}, \'Deploy switched proceeds\')">Buy in Coin ↗</button>'
            exec_u = (
                f'<div class="action-btns">'
                f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(ua["name"]))}, \'{sw_q:.3f}\')">Switch {sw_q:,.1f} ICICI</button>'
                f'{buy_t_btn}'
                f'</div>'
            )
        else:
            exec_u = '<div class="muted" style="margin-top:4px">1) Stop ICICI SIP now · 2) Queue switch Apr 1 LTCG reset.</div>'
        upgrade_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(ua["name"])}</strong><div style="margin-top:4px">{_render_broker_badge(ua["broker"], ua.get("b_short", ""))}</div></td>'
            f'<td>{u_badge}</td>'
            f'<td class="num">{qty_info}</td>'
            f'<td><strong>{_e(ua["target_instrument"])}</strong><div class="muted">{_e(tgt_sub)}</div></td>'
            f'<td>{exec_u}</td>'
            f'</tr>'
        )
    upgrade_rows_html = "".join(upgrade_rows_list) or '<tr><td colspan="5" class="muted">All equity core holdings are already in Direct Index / low-cost active funds.</td></tr>'

    fd_cmp = mf.get("fd_vs_mf") or {}
    fd_cmp_rows_list = []
    for fr in (fd_cmp.get("rows") or []):
        rec_kind = fr.get("rec_kind", "KEEP")
        badge_act = "INVEST" if rec_kind == "SHIFT" else ("SELL" if rec_kind == "PREPAY" else ("TRIM" if rec_kind == "KEEP_SPLIT" else "HOLD"))
        dl = fr.get("days_left")
        mat_str = f"{fr['maturity_date']} ({dl}d)" if dl is not None and fr.get("maturity_date") else ("Liquid / Sweep (Immediate)" if not fr.get("maturity_date") else fr.get("maturity_date"))
        mv_amt = float(fr.get("move_amt") or 0.0)
        sg_amt = float(fr.get("safeguard_amt") or 0.0)
        ex_c = float(fr.get("move_extra_cons_rs") or fr.get("extra_cons_rs") or 0.0)
        ex_e = float(fr.get("move_extra_exempt_rs") or fr.get("extra_exempt_rs") or 0.0)
        extra_str = (
            f"+{_inr(ex_c)}/yr (to +{_inr(ex_e)})"
            if mv_amt > 0 and ex_c > 0 else ("Matches or beats taxed Arbitrage" if rec_kind == "KEEP" else "-")
        )
        split_html = ""
        if sg_amt > 0 and mv_amt > 0:
            split_html = f'<div class="muted">Keep Safe: <strong>{_inr(sg_amt)}</strong> · Move: <strong class="pos">{_inr(mv_amt)}</strong></div>'
        elif mv_amt > 0:
            split_html = f'<div class="muted">Move All: <strong class="pos">{_inr(mv_amt)}</strong></div>'
        else:
            split_html = f'<div class="muted">Keep Safe: <strong>{_inr(sg_amt)}</strong></div>'
        coin_note = json.dumps(f"Deploy {_inr(mv_amt)} from {fr['fd_id']} into Direct Arbitrage MF")
        coin_btn = (
            f'<div class="action-btns"><button type="button" class="btn-xs btn-coin" '
            f'onclick="executeCoinAction(\'Direct Arbitrage MF\', {_e(coin_note)})">Shift {_inr(mv_amt)} to Arbitrage (Coin) ↗</button></div>'
            if mv_amt > 0 else ""
        )
        sg_note = str(fr.get("safeguard_note") or "")
        ar_txt = str(fr.get("auto_renew") or "-")
        if ar_txt.lower() in ("nan", "none", ""):
            ar_txt = "No lock (Liquid)"
        fd_cmp_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(fr["fd_id"])}</strong> · {_e(fr["bank"])}<div class="muted">{_e(fr["holder"])} ({fr["eff_slab_pct"]:.0f}% slab) · {_e(fr["purpose"] or "General")}</div></td>'
            f'<td class="num"><strong>{_inr(fr["principal"])}</strong>{split_html}</td>'
            f'<td class="num">{fr["gross_pct"]:.2f}%<div class="muted">Net: <strong>{fr["post_tax_pct"]:.2f}%</strong></div></td>'
            f'<td class="num pos">{fr["arb_ltcg_pct"]:.2f}% – {fr["arb_exempt_pct"]:.2f}%<div class="muted">{_e(extra_str)}</div></td>'
            f'<td>{_e(mat_str)}<div class="muted">Auto-renew: {_e(ar_txt)}</div></td>'
            f'<td>{_badge_for_action(badge_act, fr.get("winner_label") or fr["recommendation"])}'
            f'<div style="font-size:12px;margin-top:4px">{_e(fr["rationale"])}</div>'
            f'<div class="muted" style="margin-top:3px"><strong>Safeguard:</strong> {_e(sg_note)}</div>{coin_btn}</td>'
            f'</tr>'
        )
    fd_cmp_rows_html = "".join(fd_cmp_rows_list) or '<tr><td colspan="6" class="muted">No Fixed Deposits loaded in data/inbox/fixed_deposits.csv.</td></tr>'
    sg_rules_html = "".join(
        f'<div class="alert-item {"alert-warn" if idx == 1 else ""}">{_e(rule)}</div>'
        for idx, rule in enumerate(fd_cmp.get("safeguard_rules") or [])
    )

    passive_switch_alert = (
        f'<div class="alert-item alert-warn" style="margin-bottom:12px"><strong>Passive Upgrade Opportunity ({pa.get("switch_to_index_count", 0)} funds):</strong> Move Regular Large-Cap / Gold-Silver FoF / Thematic holdings into low-TER Direct Index (`Nifty 50` / `Nifty 500`) or Direct Gold/Silver ETFs (`GOLDBEES` / `SILVERBEES`) as LTCG room opens.</div>'
        if pa.get("switch_to_index_count", 0) > 0 else ""
    )

    mf_cnts = mf.get("mf_action_counts") or {"BUY": 0, "SELL": 0, "TRIM": 0, "HOLD": 0}
    icici_mf_cnt = sum(1 for c in cons_mfs if _broker_group(c.get("broker", "")) == "ICICI Direct")
    zerodha_mf_cnt = sum(1 for c in cons_mfs if _broker_group(c.get("broker", "")) == "Zerodha")
    cons_rows_list = []
    for c in cons_mfs:
        fk = c["final_kind"]
        badge_act = "INVEST" if fk == "BUY" else fk
        pnl_cls = "pos" if c["pnl"] >= 0 else "neg"
        vm = c.get("varsity_metrics") or {}
        v_metrics_line = (
            f"3Y {vm['roll_3y_med']:.1f}% · Sharpe {vm['sharpe']:.2f} · DownCap {vm['down_capture']:.0f}%"
            if vm.get("sharpe") is not None and vm.get("down_capture") is not None and vm.get("roll_3y_med") is not None
            else (f"Sharpe {vm['sharpe']:.2f}" if vm.get("sharpe") is not None else "Pending MF Refresh")
        )
        trail_line = f"Trail ~{_inr(c['annual_trail_fee'])}/yr" if c["annual_trail_fee"] > 0 else "Zero trail"
        c_brk = str(c.get("broker") or ("Zerodha" if c.get("plan_type") == "Direct" else "ICICI Direct"))
        c_brk_grp = _broker_group(c_brk)
        plan_pill = (
            f'<span class="badge {"badge-hold" if c["plan_type"] == "Direct" else "badge-trim"}">{_e(c["plan_type"])}</span>'
        )
        t_anchor, t_sub = tax_anchor_by_name.get(str(c["name"]).strip().upper(), ("#mf-study-1", "B.1–B.4"))
        if c["plan_type"] == "Regular" and c["switch_units"] > 0:
            exec_btn = (
                f'<div class="action-btns">'
                f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(c["name"]))}, \'{c["switch_units"]:.3f}\')">Switch {c["switch_units"]:,.1f} ICICI</button>'
                f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(c["passive_call"]))}, \'Buy Direct in Coin\')">Coin Direct</button>'
                f'</div>'
            )
        elif fk == "BUY":
            exec_btn = (
                f'<div class="action-btns">'
                f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(c["name"]))}, \'BUY / SIP in Zerodha Coin\')">Coin BUY / SIP ↗</button>'
                f'</div>'
            )
        elif fk == "SELL":
            exec_btn = (
                f'<div class="action-btns">'
                f'<button type="button" class="btn-xs btn-icici-sell" onclick="executeIciciMfSwitch({_e(json.dumps(c["name"]))}, \'{c["units"]:.3f}\')">Exit ICICI All</button>'
                f'<button type="button" class="btn-xs btn-coin" onclick="executeCoinAction({_e(json.dumps(c["passive_call"]))}, \'Rebuy Direct in Coin\')">Rebuy Direct</button>'
                f'</div>'
            )
        else:
            exec_btn = (
                f'<div class="action-btns"><button type="button" class="btn-xs btn-copy" onclick="openMfStudyDetail(\'tax\', {_e(json.dumps(c["name"]))}, {_e(json.dumps(t_anchor))})">Study Details ({_e(t_sub)}) ↘</button></div>'
            )

        final_lbl = f"{c['final_call']} ({c['quant_score']}/100)"
        cons_rows_list.append(
            f'<tr class="mf-row" data-name="{_e(c["name"])}" data-kind="{_e(fk)}" data-broker="{_e(c_brk_grp)}">'
            f'<td><strong>{_e(c["name"])}</strong><div style="margin-top:4px;display:flex;gap:5px;flex-wrap:wrap;align-items:center">{_render_broker_badge(c_brk, c.get("b_short", ""))}{plan_pill}<span class="muted">{_e(c["strategy_layer"])}</span></div></td>'
            f'<td class="num"><strong>{_inr(c["value"])}</strong><div class="muted">Inv: {_inr(c["invested"])} ({c["units"]:,.1f}u)</div><div class="muted">Buy {c["avg_nav"]:.2f} / Cur {c["cur_nav"]:.2f}</div><div class="{pnl_cls}">{_inr(c["pnl"], True)} ({c["pnl_pct"]:+.1f}%)</div></td>'
            f'<td><div><strong>{_e(c["tax_study_call"])}</strong></div><div class="muted">{_e(trail_line)}</div><div><button type="button" class="study-jump" onclick="openMfStudyDetail(\'tax\', {_e(json.dumps(c["name"]))}, {_e(json.dumps(t_anchor))})">Open {_e(t_sub)} Switch Detail ↘</button></div></td>'
            f'<td>{_badge_for_verdict(c["varsity_call"])}<div class="muted" style="margin-top:4px">{_e(v_metrics_line)}</div><div><button type="button" class="study-jump" onclick="openMfStudyDetail(\'varsity\', {_e(json.dumps(c["name"]))})">Open Varsity Metrics ↘</button></div></td>'
            f'<td class="sig">{_e(c["passive_call"])}<div><button type="button" class="study-jump" onclick="openMfStudyDetail(\'passive\', {_e(json.dumps(c["name"]))})">Open Passive Audit (C) ↘</button></div></td>'
            f'<td><div>{_badge_for_action(badge_act, final_lbl)}</div>'
            f'<div class="muted" style="margin-top:4px">{_e(c["final_reason"])}</div>{exec_btn}</td>'
            f'</tr>'
        )
    cons_mf_rows_html = "".join(cons_rows_list)
    if cons_mf_rows_html:
        cons_mf_rows_html += (
            '<tr id="mf-empty-row" style="display:none"><td colspan="6">'
            '<div class="alert-item" style="margin:6px 0">'
            '<strong>No matching Mutual Funds</strong> under <em>A. Consolidated Mutual Fund Recommendations</em> for the selected Action / Broker / Search filter. '
            '<button type="button" class="btn-xs btn-copy" onclick="resetMfFilters()" style="margin-left:8px">Reset Filters</button>'
            '</div></td></tr>'
        )
    else:
        cons_mf_rows_html = (
            '<tr id="mf-empty-row"><td colspan="6">'
            '<div class="alert-item" style="margin:6px 0">No mutual fund holdings found. Upload your ICICI Mutual Fund / Zerodha Coin export in Overview &rarr; Inbox.</div>'
            '</td></tr>'
        )

    tax_cards = "".join(
        f'<div class="alert-item"><strong>{_e(t)}:</strong> {_e(desc)}</div>'
        for t, desc in mf["tax_playbook"]
    )

    body = f"""
    <div class="page-header">
      <div>
        <h1 class="page-title">3. Mutual Funds, Switches &amp; Tax Playbook</h1>
        <p class="page-sub">Regular-to-Direct Commission Elimination, Goal SIP Allocation &amp; Risk-Adjusted Fund Audit</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <a href="https://coin.zerodha.com/funds" target="_blank" rel="noopener" class="btn btn-primary">Open Zerodha Coin ↗</a>
        <a href="https://secure.icicidirect.com" target="_blank" rel="noopener" class="btn btn-outline">Open ICICI Direct ↗</a>
      </div>
    </div>

    <section class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">Regular MFs (Commission-Bearing)</div>
        <div class="kpi-val">{_inr(mf['tot_reg_val'])}</div>
        <div class="kpi-note">{mf['reg_count']} Regular funds · ~{_inr(mf['tot_trail'])}/yr trail drag</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">This FY Switch Plan</div>
        <div class="kpi-val">{_inr(mf['tot_sw_val'])}</div>
        <div class="kpi-note">Uses {_inr(mf['ltcg_used'])} / {_inr(mf['ltcg_limit'])} remaining LTCG room (Realized eq. LTCG: {_inr(mf.get('ledger_fy_ltcg', 0), True)})</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Loss Offset Created</div>
        <div class="kpi-val pos">{_inr(mf['loss_offset_created'])}</div>
        <div class="kpi-note">From Regular loss FOF / equity loss exits</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Direct Plan MFs</div>
        <div class="kpi-val">{_inr(mf['tot_dir_val'])}</div>
        <div class="kpi-note">{len(mf['direct_mfs'])} Direct funds (Zero trail commission)</div>
      </div>
    </section>

    <section id="mf-consolidated" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">A. Consolidated Mutual Fund Recommendations (All Studies Reconciled)</h2>
          <p class="card-sub">Execution guideline: Filter by Action, Broker, or Search below, and click any study column header or cell link to jump straight into its matching detail table — <button type="button" class="study-jump" onclick="openMfStudyDetail('tax', '', '#mf-study-1')">Study 1: Tax / Switch (B.1–B.4) ↘</button> · <button type="button" class="study-jump" onclick="openMfStudyDetail('varsity')">Study 2: Varsity Risk (B.5) ↘</button> · <button type="button" class="study-jump" onclick="openMfStudyDetail('passive')">Study 3: Passive / Fee (C) ↘</button>.</p>
        </div>
      </div>
      <div class="toolbar" style="background:#f8fafc;margin-bottom:12px;padding:10px 12px;border-radius:10px">
        <div class="pill-group">
          <button type="button" class="filter-pill active" data-mfact="ALL" onclick="setMfFilter('ALL', this)">All Schemes ({len(cons_mfs)})</button>
          <button type="button" class="filter-pill" data-mfact="BUY" onclick="setMfFilter('BUY', this)">BUY / SIP Direct ({mf_cnts.get('BUY', 0)})</button>
          <button type="button" class="filter-pill" data-mfact="SELL" onclick="setMfFilter('SELL', this)">SELL / Exit Regular ({mf_cnts.get('SELL', 0)})</button>
          <button type="button" class="filter-pill" data-mfact="TRIM" onclick="setMfFilter('TRIM', this)">TRIM / Part-Switch ({mf_cnts.get('TRIM', 0)})</button>
          <button type="button" class="filter-pill" data-mfact="HOLD" onclick="setMfFilter('HOLD', this)">HOLD ({mf_cnts.get('HOLD', 0)})</button>
        </div>
        <div class="pill-group">
          <button type="button" class="filter-pill active" data-mfbrk="ALL" onclick="setMfBrokerFilter('ALL', this)">All Brokers ({len(cons_mfs)} MFs)</button>
          <button type="button" class="filter-pill" data-mfbrk="ICICI Direct" onclick="setMfBrokerFilter('ICICI Direct', this)">ICICI Direct ({icici_mf_cnt} MFs)</button>
          <button type="button" class="filter-pill" data-mfbrk="Zerodha" onclick="setMfBrokerFilter('Zerodha', this)">Zerodha ({zerodha_mf_cnt} MFs)</button>
          <input id="mf-search" class="input-sm" type="search" placeholder="Search scheme..." oninput="applyMfFilters()">
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Scheme &amp; Layer</th><th class="num">Situation (Buy / Cur / Profit)</th><th><button type="button" class="th-jump" onclick="openMfStudyDetail('tax', '', '#mf-study-1')">Study 1: Tax / Switch ↘</button></th><th><button type="button" class="th-jump" onclick="openMfStudyDetail('varsity')">Study 2: Varsity Risk ↘</button></th><th><button type="button" class="th-jump" onclick="openMfStudyDetail('passive')">Study 3: Passive / Fee ↘</button></th><th>Consolidated Call (Score) &amp; Execute</th></tr></thead>
          <tbody>{cons_mf_rows_html}</tbody>
        </table>
      </div>
    </section>

    <details id="mf-study-details" class="card">
      <summary style="cursor:pointer;list-style:none">
        <div class="card-header" style="margin-bottom:0">
          <div>
            <h2 class="card-title">B. Study Details Breakdown (Study 1: B.1–B.4 Tax/Switch · Study 2: B.5 Varsity Risk) ▾</h2>
            <p class="card-sub">Mirrors Section A's Study 1 &amp; Study 2 columns with consistent Status &amp; Execute actions across all 4 tax buckets (Regular Loss, Equity LTCG, Debt Slab-Taxed, Direct Coin) and Varsity metrics.</p>
          </div>
          <span class="badge badge-neutral">Click to Expand / Collapse</span>
        </div>
      </summary>
      <div style="margin-top:16px">
        <div class="alert-item" style="margin-bottom:14px">
          <strong>Execution Order:</strong> <strong>1) B.1</strong> Exit loss-making Regular MFs first (0 tax + loss offset) &rarr; <strong>2) B.2</strong> Switch eligible Regular Equity/Hybrid units up to Rs. 1.25L/yr LTCG limit &rarr; <strong>3) B.3</strong> Review Debt Regular MFs (slab-taxed, not LTCG-exempt) &rarr; <strong>4) B.4 &amp; B.5</strong> Verify Coin Direct MFs pass Varsity risk/return before continuing SIPs.
        </div>

        <div id="mf-study-1" style="margin-bottom:18px">
          <div style="margin-bottom:12px">
            <h3 style="margin:0 0 2px;font-size:15px">Study 1: Tax / Switch Breakdown by Tax Bucket (B.1 – B.4)</h3>
            <p class="card-sub">Every Mutual Fund sits in one of 4 tax buckets below; each table uses a uniform <strong>Status &amp; Execute</strong> column.</p>
          </div>

          <div id="mf-study-b1" style="margin-bottom:16px">
            <h4 style="margin:0 0 2px;font-size:14px">B.1 Immediate Loss-Making Regular Switches (0 Tax + Loss Offset)</h4>
            <p class="card-sub" style="margin-bottom:8px">Intent: Exit all loss-making Regular units on ICICI Direct now to stop 0.9%/yr commission and book capital loss offset, then deploy via Coin Direct.</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Scheme &amp; Target</th><th class="num">Units</th><th class="num">NAV</th><th class="num">Value</th><th class="num">Loss</th><th class="num">Switch Units</th><th>Status &amp; Execute</th></tr></thead>
                <tbody>{loss_rows}</tbody>
              </table>
            </div>
          </div>

          <div id="mf-study-b2" style="margin-bottom:16px">
            <h4 style="margin:0 0 2px;font-size:14px">B.2 Equity / Hybrid Regular → Direct LTCG Switch Plan (Budget: Rs. {mf['ltcg_limit']:,.0f}/yr · Deferred: {_inr(mf['deferred_equity_val'])})</h4>
            <p class="card-sub" style="margin-bottom:8px">Intent: Redeem/switch only FIFO (&gt;12-month) Equity/Hybrid units within your annual tax-free LTCG budget; defer excess until April 1 reset.</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Scheme &amp; Target</th><th class="num">Total Units</th><th class="num">Value</th><th class="num">Total P&amp;L</th><th class="num">Switch Units</th><th class="num">Switch Amt</th><th class="num">Est. LTCG</th><th>Status &amp; Execute</th></tr></thead>
                <tbody>{eq_sw_rows}</tbody>
              </table>
            </div>
          </div>

          <div id="mf-study-b3" style="margin-bottom:16px">
            <h4 style="margin:0 0 2px;font-size:14px">B.3 Debt Regular Mutual Funds ({mf['tax_slab_pct']}% Slab-Taxed · Why Kept Separate from B.2)</h4>
            <p class="card-sub" style="margin-bottom:8px">Intent: Debt MF gains are taxed at your {mf['tax_slab_pct']}% income slab (no Rs. 1.25L equity LTCG exemption), so do NOT auto-switch them with Equity LTCG — hold unless shifting idle cash to Arbitrage MF (Section D).</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Scheme &amp; Target</th><th class="num">Units</th><th class="num">Value</th><th class="num">Total Gain</th><th>Tax Impact</th><th>Status &amp; Execute</th></tr></thead>
                <tbody>{debt_rows}</tbody>
              </table>
            </div>
          </div>

          <div id="mf-study-b4" style="margin-bottom:8px">
            <h4 style="margin:0 0 2px;font-size:14px">B.4 Direct Plan Mutual Funds (Zero Commission Holdings on Zerodha Coin)</h4>
            <p class="card-sub" style="margin-bottom:8px">Intent: Direct plans already charge 0% distributor commission (no broker switch required); Status &amp; Execute shows whether to continue SIPs or replace Underperformers based on Study 2 (Varsity).</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Scheme &amp; Class</th><th class="num">Units</th><th class="num">Value</th><th class="num">Total P&amp;L</th><th>Commission</th><th>Status &amp; Execute</th></tr></thead>
                <tbody>{dir_rows}</tbody>
              </table>
            </div>
          </div>
        </div>

        <div id="mf-study-2">
          <h3 style="margin:0 0 2px;font-size:15px">Study 2: B.5 Varsity Risk &amp; Quality Audit (3Y/5Y Rolling · Sharpe · Sortino · Capture vs. Nifty 50)</h3>
          <p class="card-sub" style="margin-bottom:8px">Intent: Risk-adjusted peer audit backing Section A Study 2 — verify Sharpe, Sortino, and Down-Capture &le; 100% before continuing SIPs or switching into the Direct equivalent.</p>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Scheme &amp; Layer</th><th>Plan</th><th class="num">3Y Roll (Min)</th><th class="num">5Y Roll</th><th class="num">SD %</th><th class="num">Sharpe</th><th class="num">Sortino</th><th class="num">Up / Down</th><th class="num">Diff / TE</th><th>Status &amp; Execute (Varsity Call)</th></tr></thead>
              <tbody>{varsity_rows}</tbody>
            </table>
          </div>
        </div>
      </div>
    </details>

    <section id="mf-passive-audit" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">C. Passive Core Step-by-Step Upgrade Plan</h2>
          <p class="card-sub">Execution guideline: Execute Step 1–2 switches now (within 0-tax loss offset &amp; FY LTCG room) and queue Step 3 for Apr 1 reset. Monthly SIPs, Kids Goal One-Time Buys &amp; Demat ETF Execution Rules live in <a href="/sip-plan" style="font-weight:700">7. SIP &amp; Kids Goal Plan →</a>.</p>
        </div>
      </div>
      {passive_switch_alert}
      <h3 style="margin:4px 0 8px;font-size:14.5px">C.1 Core Passive Mix &amp; Execution Budgets</h3>
      <section class="kpi-grid" style="margin-bottom:14px">
        <div class="kpi-card"><div class="kpi-label">Passive Core Index Share</div><div class="kpi-val">{pa.get('passive_core_pct', 0):.1f}%</div><div class="kpi-note">{_inr(pa.get('passive_eq_val', 0))} of Equity MFs + ETFs</div></div>
        <div class="kpi-card"><div class="kpi-label">Execute Now (Loss + FY LTCG)</div><div class="kpi-val pos">{_inr(pa.get('immediate_switch_rs', 0))}</div><div class="kpi-note">Ready to switch today with 0 tax</div></div>
        <div class="kpi-card"><div class="kpi-label">Queue Apr 1 (Stop SIPs Now)</div><div class="kpi-val">{_inr(pa.get('apr1_switch_rs', 0))}</div><div class="kpi-note">Hold until FY LTCG reset</div></div>
        <div class="kpi-card"><div class="kpi-label">Gold &amp; Silver Holdings</div><div class="kpi-val">{_inr(pa.get('gold_silver_val', 0))}</div><div class="kpi-note">Target band: ~10–20% (prefer ETF over FoF)</div></div>
      </section>
      <h3 style="margin:0 0 8px;font-size:14.5px">C.2 Step-by-Step Regular MF → Direct Index / Gold ETF Execution Table</h3>
      <div class="table-wrap" style="margin-bottom:16px">
        <table>
          <thead><tr><th>Regular Fund to Exit</th><th>Timing &amp; Broker</th><th class="num">Switch Qty &amp; Amt</th><th>Target Direct Index / ETF &amp; Est. Qty</th><th>Status &amp; Execute</th></tr></thead>
          <tbody>{upgrade_rows_html}</tbody>
        </table>
      </div>
      <div class="alert-item" style="margin-bottom:0;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
        <div><strong>Monthly SIP Deployment, Kids Target One-Time Buys &amp; Demat ETF Execution Rules:</strong> Sized tightly to your monthly surplus &amp; stock exit proceeds in the dedicated SIP tab.</div>
        <a href="/sip-plan" class="btn-xs btn-coin">Open 7. SIP &amp; Kids Goal Plan →</a>
      </div>
    </section>

    <section id="mf-fd-vs-mf" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">D. Fixed Deposit vs. Mutual Fund Execution &amp; Safeguard Plan</h2>
          <p class="card-sub">Clear-cut verdict: Self at {fd_cmp.get('self_slab_pct', 30):.0f}% slab shifts excess cash above the Emergency Buffer to Direct Arbitrage MF ({fd_cmp.get('arb_post_tax_ltcg_pct', 6.13):.2f}%–{fd_cmp.get('arb_post_tax_exempt_pct', 7.0):.2f}% net){f" or prepays {fd_cmp['top_loan_name']} ({fd_cmp['top_loan_rate']:.2f}%)" if fd_cmp.get('top_loan_name') else ""}{f"; Spouse at {fd_cmp['spouse_slab_pct']:.0f}% slab keeps 6%+ FDs until maturity" if fd_cmp.get('spouse_slab_pct') is not None else ""}.</p>
        </div>
      </div>
      <div class="alert-item alert-ok" style="margin-bottom:14px">
        <strong>Clear Verdict (Which Is Better &amp; Why):</strong> {_e(fd_cmp.get('winner_verdict') or '')}
      </div>
      <section class="kpi-grid" style="margin-bottom:14px">
        <div class="kpi-card"><div class="kpi-label">Safeguarded Emergency Buffer</div><div class="kpi-val">{_inr(fd_cmp.get('protected_emergency_rs', 0))}</div><div class="kpi-note">Keep T+0 / T+1 accessible (never in equity)</div></div>
        <div class="kpi-card"><div class="kpi-label">Move Now (Self Excess Cash)</div><div class="kpi-val pos">{_inr(fd_cmp.get('actionable_move_rs', 0))}</div><div class="kpi-note">Earns +{_inr(fd_cmp.get('move_extra_cons_rs', 0))}/yr (to +{_inr(fd_cmp.get('move_extra_exempt_rs', 0))}/yr) in Arbitrage</div></div>
        <div class="kpi-card"><div class="kpi-label">Keep Till Maturity (0%-Slab FD)</div><div class="kpi-val">{_inr(fd_cmp.get('keep_fd_rs', 0))}</div><div class="kpi-note">Hold to maturity (disable auto-renew)</div></div>
        <div class="kpi-card"><div class="kpi-label">Total FD &amp; Cash Pool</div><div class="kpi-val">{_inr(fd_cmp.get('total_principal', 0))}</div><div class="kpi-note">Weighted post-tax {fd_cmp.get('weighted_post_tax_pct', 0):.2f}% vs Arbitrage {fd_cmp.get('arb_post_tax_ltcg_pct', 6.13):.2f}%–{fd_cmp.get('arb_post_tax_exempt_pct', 7.0):.2f}%</div></div>
      </section>
      <h3 style="margin:0 0 8px;font-size:14.5px">D.1 Account-by-Account FD / Cash Decision &amp; Execution Table</h3>
      <div class="table-wrap" style="margin-bottom:14px">
        <table>
          <thead><tr><th>FD &amp; Holder</th><th class="num">Principal (Keep Safe vs Move)</th><th class="num">FD Gross / Net</th><th class="num">Direct Arbitrage MF (Net)</th><th>Maturity &amp; Auto-Renew</th><th>Clear-Cut Verdict, Safeguards &amp; Execute</th></tr></thead>
          <tbody>{fd_cmp_rows_html}</tbody>
        </table>
      </div>
      <h3 style="margin:0 0 8px;font-size:14.5px">D.2 Mandatory Capital Safeguards (Where to Protect Money)</h3>
      <div class="alert-list">{sg_rules_html}</div>
    </section>

    <section id="mf-tax-playbook" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">E. {_e(mf.get('tax_playbook_heading', 'Tax-Saving Playbook'))}</h2>
          <p class="card-sub">Execution guideline: Apply annual PAN-bucket optimization, LTCG harvesting windows, and Corporate NPS / tax deductions across family accounts.</p>
        </div>
      </div>
      <div class="alert-list">{tax_cards}</div>
    </section>
    """
    extra_js = r"""
    window.__mfFilter = 'ALL';
    window.__mfBrokerFilter = 'ALL';

    function setMfFilter(kind, btn) {
      window.__mfFilter = kind;
      document.querySelectorAll('.toolbar .filter-pill[data-mfact]').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
      applyMfFilters();
    }

    function setMfBrokerFilter(brk, btn) {
      window.__mfBrokerFilter = brk;
      document.querySelectorAll('.toolbar .filter-pill[data-mfbrk]').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
      applyMfFilters();
    }

    function resetMfFilters() {
      const sEl = document.getElementById('mf-search');
      if (sEl) sEl.value = '';
      setMfFilter('ALL', document.querySelector('.toolbar .filter-pill[data-mfact="ALL"]'));
      setMfBrokerFilter('ALL', document.querySelector('.toolbar .filter-pill[data-mfbrk="ALL"]'));
    }

    function applyMfFilters() {
      const q = (document.getElementById('mf-search')?.value || '').trim().toUpperCase();
      const brkF = window.__mfBrokerFilter || 'ALL';
      let visibleMf = 0;
      document.querySelectorAll('tr.mf-row').forEach(row => {
        const nm = (row.dataset.name || '').toUpperCase();
        const k = row.dataset.kind || '';
        const brk = row.dataset.broker || '';
        const matchK = window.__mfFilter === 'ALL' || k === window.__mfFilter;
        const matchB = brkF === 'ALL' || brk === brkF;
        const matchQ = !q || nm.includes(q);
        const show = matchK && matchB && matchQ;
        row.style.display = show ? '' : 'none';
        if (show) visibleMf += 1;
      });
      const mfEmpty = document.getElementById('mf-empty-row');
      if (mfEmpty) mfEmpty.style.display = visibleMf === 0 ? '' : 'none';

      document.querySelectorAll('tr.mf-sub-row').forEach(row => {
        const nm = (row.dataset.name || '').toUpperCase();
        const brk = row.dataset.broker || '';
        const matchB = brkF === 'ALL' || brk === brkF;
        const matchQ = !q || nm.includes(q);
        row.style.display = (matchB && matchQ) ? '' : 'none';
      });
    }

    function openMfStudyDetail(studyKind, schemeName, subAnchor) {
      const flashEl = (el) => {
        if (!el) return;
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el.classList.remove('mf-row-flash');
        void el.offsetWidth;
        el.classList.add('mf-row-flash');
        setTimeout(() => el.classList.remove('mf-row-flash'), 2200);
      };
      if (studyKind === 'passive') {
        const sec = document.getElementById('mf-passive-audit');
        flashEl(sec);
        return;
      }
      const det = document.getElementById('mf-study-details');
      if (det) det.open = true;
      const containerId = studyKind === 'varsity' ? '#mf-study-2' : (subAnchor || '#mf-study-1');
      const container = document.querySelector(containerId) || document.getElementById('mf-study-details');
      if (schemeName && container) {
        const norm = schemeName.trim().toUpperCase();
        const rows = Array.from(container.querySelectorAll('tr.mf-sub-row'));
        const match = rows.find(r => (r.dataset.name || '').trim().toUpperCase() === norm)
          || rows.find(r => (r.dataset.name || '').trim().toUpperCase().includes(norm));
        if (match) {
          if (match.style.display === 'none') match.style.display = '';
          flashEl(match);
          return;
        }
      }
      if (container) container.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    document.addEventListener('DOMContentLoaded', () => {
      const llmSel = document.getElementById('ai-llm-select');
      const savedLlm = localStorage.getItem('pa_llm_choice');
      if (llmSel && savedLlm) {
        const opt = Array.from(llmSel.options).find(o => o.value === savedLlm && !o.disabled);
        if (opt) llmSel.value = savedLlm;
      }
      const params = new URLSearchParams(window.location.search);
      const act = (params.get('action') || params.get('filter') || '').trim().toUpperCase();
      if (act) {
        const btn = document.querySelector(`.toolbar .filter-pill[data-mfact="${act}"]`);
        if (btn) setMfFilter(act, btn);
      }
    });
    """
    return _render_shell("Mutual Funds & Tax", "mf", mf["ref_date"], body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def render_sip_plan_page(data: dict) -> str:
    """Page 7: Monthly SIP Deployment, Kids Target One-Time Buys, Existing SIP Audit & Demat ETF Rules."""
    mf = data["mutual_funds"]
    sip_plan = mf.get("sip_plan") or {}
    ref_dt_lbl = str(sip_plan.get("ref_date") or mf["ref_date"])
    pa = mf.get("passive_audit") or {}

    monthly_surplus = float(sip_plan.get("monthly_surplus") or mf.get("surplus") or 0.0)
    monthly_planned_rs = float(sip_plan.get("monthly_planned_rs") or 0.0)
    monthly_remaining_rs = float(sip_plan.get("monthly_remaining_rs") or max(0.0, monthly_surplus - monthly_planned_rs))

    ot_plan = sip_plan.get("one_time_plan") or {}
    sell_proceeds_est = float(ot_plan.get("sell_proceeds_est") or 0.0)
    ot_budget = float(ot_plan.get("planning_budget") or 0.0)
    kids_budget_rs = float(ot_plan.get("kids_budget_rs") or ot_budget)
    kids_planned_rs = float(ot_plan.get("kids_planned_rs") or ot_plan.get("planned_rs") or 0.0)
    sat_items = ot_plan.get("satellite_items") or []
    sat_planned_rs = float(ot_plan.get("satellite_planned_rs") or 0.0)
    sat_pct = float(ot_plan.get("satellite_pct") or 0.0)
    cfg_sat_pct = float(ot_plan.get("configured_satellite_pct") or 0.0)
    qual_wl_cnt = int(ot_plan.get("qualified_watchlist_count") or 0)
    is_sample_budget = bool(ot_plan.get("is_sample_budget"))
    ot_planned_rs = float(ot_plan.get("planned_rs") or 0.0)
    ot_remaining_rs = float(ot_plan.get("remaining_rs") or max(0.0, ot_budget - ot_planned_rs))

    combined_budget_rs = float(sip_plan.get("combined_budget_rs") or (monthly_surplus + ot_budget))
    combined_planned_rs = float(sip_plan.get("combined_planned_rs") or (monthly_planned_rs + ot_planned_rs))

    # A.1 Goal-by-goal monthly SIP rows
    sip_goal_rows_list = []
    for row in (mf.get("allocations") or []):
        legs_html_parts = []
        for lg in (row.get("sip_legs") or []):
            px = float(lg.get("price") or 0.0)
            u_mo = float(lg.get("units_per_mo") or 0.0)
            px_s = f" @ Rs. {px:,.2f}" if px > 0 else ""
            qty_s = f" → <strong>{u_mo:g} {lg.get('qty_unit', '')}</strong>" if u_mo > 0 else ""
            legs_html_parts.append(
                f'<div><strong>{_e(lg["instrument"])}</strong> ({lg.get("pct", 0)}% · {_inr(lg.get("amount", 0))}/mo){_e(px_s)}{qty_s} '
                f'<span class="muted">· {_e(lg.get("broker", ""))}</span></div>'
            )
        legs_html = "".join(legs_html_parts) or f'<div>{_e(row.get("preferred_fund", ""))}</div>'
        st_txt = str(row.get("status") or "")
        st_badge = _badge_for_action("INVEST" if "FUNDED" in st_txt.upper() else "TRIM", st_txt)
        sip_goal_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(row["label"])}</strong><div class="muted">{row.get("yrs", 0):.1f}y horizon · Target {row.get("target_year") or "-"}</div></td>'
            f'<td>{st_badge}</td>'
            f'<td class="num"><strong>{_inr(row.get("alloc_sip", 0))}/mo</strong></td>'
            f'<td class="num">{_inr(row.get("req_sip", 0))}/mo</td>'
            f'<td>{legs_html}</td>'
            f'</tr>'
        )
    sip_goal_rows_html = "".join(sip_goal_rows_list) or '<tr><td colspan="5" class="muted">No goals configured yet. Add your family &amp; kids goals in Settings.</td></tr>'

    # A.2 Consolidated monthly order schedule
    sched_items = sip_plan.get("new_sip_schedule") or []
    sched_rows_list = []
    tot_target_amt = 0.0
    for item in sched_items:
        px = float(item.get("price") or 0.0)
        t_amt = float(item.get("total_amt") or 0.0)
        act_amt = float(item.get("actual_amt") or t_amt)
        tot_target_amt += t_amt
        qty = float(item.get("est_qty") or 0.0)
        px_str = f"Rs. {px:,.2f}" if px > 0 else "Live NAV"
        qty_str = f"<strong>{qty:g} {_e(item.get('qty_unit', ''))}</strong>" if qty > 0 else "-"
        if item.get("kind") == "Core ETF" and px > 0 and qty >= 1:
            ord_btn = _broker_action_buttons("Zerodha", item["instrument"], "BUY", int(round(qty)), px, label=f"Kite BUY {int(round(qty))} {item['instrument']}")
        else:
            ord_btn = (
                f'<div class="action-btns"><button type="button" class="btn-xs btn-coin" '
                f'onclick="executeCoinAction({_e(json.dumps(item["instrument"]))}, \'Monthly Coin Direct SIP\')">Start Coin SIP ↗</button></div>'
            )
        sched_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(item["instrument"])}</strong><div><span class="badge badge-hold">{_e(item["kind"])}</span> <span class="muted">{_e(item["broker"])}</span></div></td>'
            f'<td class="muted">{_e(item.get("goals_str", ""))}</td>'
            f'<td class="num">{_e(px_str)}<div class="muted">{_e(item.get("price_label", ""))}</div></td>'
            f'<td class="num">{_inr(t_amt)}/mo</td>'
            f'<td class="num"><strong>{_inr(act_amt)}/mo</strong></td>'
            f'<td class="num">{qty_str}</td>'
            f'<td>{ord_btn}</td>'
            f'</tr>'
        )
    if sched_rows_list:
        sched_rows_list.append(
            f'<tr style="background:#f8fafc;font-weight:700">'
            f'<td colspan="3">Total Monthly SIP Execution vs. {_inr(monthly_surplus)}/mo Budget</td>'
            f'<td class="num">{_inr(tot_target_amt)}/mo</td>'
            f'<td class="num pos">{_inr(monthly_planned_rs)}/mo</td>'
            f'<td class="num" colspan="2">Unallocated Buffer: {_inr(monthly_remaining_rs)}/mo</td>'
            f'</tr>'
        )
    sched_rows_html = "".join(sched_rows_list) or '<tr><td colspan="7" class="muted">No monthly SIP orders scheduled. Configure monthly surplus &amp; goals in Settings.</td></tr>'

    # B.1 Kids corpus boost summary
    ot_goal_rows_list = []
    for gs in (ot_plan.get("goal_summary") or []):
        ot_goal_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(gs["label"])}</strong></td>'
            f'<td>{gs.get("yrs", 0):.1f}y ({gs.get("target_year") or "-"})</td>'
            f'<td class="num">{_inr(gs.get("existing_corpus", 0))}</td>'
            f'<td class="num pos">+{_inr(gs.get("one_time_boost", 0))}</td>'
            f'<td class="num"><strong>{_inr(gs.get("new_corpus", 0))}</strong></td>'
            f'<td class="num">{_inr(gs.get("monthly_sip", 0))}/mo</td>'
            f'</tr>'
        )
    ot_goal_rows_html = "".join(ot_goal_rows_list) or '<tr><td colspan="6" class="muted">No Kids / Education goals configured yet.</td></tr>'

    # B.2 Exact one-time lumpsum orders
    ot_item_rows_list = []
    for it in (ot_plan.get("items") or []):
        px = float(it.get("price") or 0.0)
        qty = float(it.get("est_qty") or 0.0)
        act_c = float(it.get("actual_cost") or 0.0)
        px_str = f"Rs. {px:,.2f}" if px > 0 else "Live NAV"
        qty_str = f"<strong>{qty:g} {_e(it.get('qty_unit', ''))}</strong>" if qty > 0 else "-"
        if it.get("kind") == "Core ETF" and px > 0 and qty >= 1:
            ot_btn = _broker_action_buttons("Zerodha", it["instrument"], "BUY", int(round(qty)), px, label=f"Kite BUY {int(round(qty))} {it['instrument']}")
        else:
            ot_btn = (
                f'<div class="action-btns"><button type="button" class="btn-xs btn-coin" '
                f'onclick="executeCoinAction({_e(json.dumps(it["instrument"]))}, \'Kids Goal Lumpsum Buy\')">Lumpsum in Coin ↗</button></div>'
            )
        gate_s = str(it.get("gate_status") or "").strip()
        gate_badge = f'<div class="muted" style="font-size:11px;margin-top:2px">{_e(gate_s)}</div>' if gate_s else ""
        ot_item_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(it["goal"])}</strong><div class="muted">{it.get("yrs", 0):.1f}y · {it.get("pct", 0)}% split</div></td>'
            f'<td><strong>{_e(it["instrument"])}</strong><div><span class="badge badge-hold">{_e(it["kind"])}</span> <span class="muted">{_e(it["broker"])}</span></div>{gate_badge}</td>'
            f'<td class="num">{_e(px_str)}<div class="muted">{_e(it.get("price_label", ""))}</div></td>'
            f'<td class="num">{qty_str}</td>'
            f'<td class="num"><strong>{_inr(act_c)}</strong></td>'
            f'<td>{ot_btn}</td>'
            f'</tr>'
        )
    if ot_item_rows_list:
        b_lbl = f"Kids Budget ({_inr(kids_budget_rs)})" if sat_items else ("Sample Rs. 1L Budget" if is_sample_budget else f"Stock Exits ({_inr(ot_budget)})")
        ot_item_rows_list.append(
            f'<tr style="background:#f8fafc;font-weight:700">'
            f'<td colspan="3">Total Kids Horizon Lumpsum vs. {_e(b_lbl)}</td>'
            f'<td class="num">Residual: {_inr(ot_remaining_rs if not sat_items else max(0.0, kids_budget_rs - kids_planned_rs))}</td>'
            f'<td class="num pos">{_inr(kids_planned_rs)}</td>'
            f'<td>{_inr(ot_planned_rs)} total one-time / {_inr(ot_budget)} exit pool</td>'
            f'</tr>'
        )
    ot_item_rows_html = "".join(ot_item_rows_list) or '<tr><td colspan="6" class="muted">No one-time kids buys calculated.</td></tr>'

    # B.3 Watchlist & Market-Scan One-Time Satellite Orders (within single exit budget)
    sat_rows_list = []
    for st in sat_items:
        q_st = int(round(float(st.get("est_qty") or 0)))
        px_st = float(st.get("price") or 0.0)
        act_st = float(st.get("actual_cost") or 0.0)
        st_btn = _broker_action_buttons("Zerodha", st["symbol"], "BUY", q_st, px_st, label=f"Kite BUY {q_st} {st['symbol']}") if q_st > 0 and px_st > 0 else "-"
        sat_rows_list.append(
            f'<tr>'
            f'<td><strong>{_e(st["symbol"])}</strong> <span class="badge badge-neutral">{_e(st.get("source", "Watchlist"))}</span><div class="muted">{_e(st.get("company_name", ""))}</div></td>'
            f'<td><span class="badge badge-invest">{_e(st.get("opp_call", "BUY"))} ({st.get("score", 0)}/100)</span></td>'
            f'<td class="num">{_inr(st.get("cap_room", 0))}</td>'
            f'<td class="num">Rs. {px_st:,.2f}</td>'
            f'<td class="num"><strong>{q_st:,d} shares</strong></td>'
            f'<td class="num"><strong>{_inr(act_st)}</strong></td>'
            f'<td>{st_btn}</td>'
            f'</tr>'
        )
    if sat_rows_list:
        sat_rows_list.append(
            f'<tr style="background:#f8fafc;font-weight:700">'
            f'<td colspan="4">Total Watchlist / Scan Satellite ({sat_pct:.0f}% Slice) + Kids ({_inr(kids_planned_rs)})</td>'
            f'<td class="num">Total Unspent: {_inr(ot_remaining_rs)}</td>'
            f'<td class="num pos">{_inr(sat_planned_rs)}</td>'
            f'<td>Combined One-Time: {_inr(ot_planned_rs)} / {_inr(ot_budget)}</td>'
            f'</tr>'
        )
    if sat_rows_list:
        sat_section_html = (
            '<h3 style="margin:16px 0 8px;font-size:14.5px">B.3 Watchlist &amp; Market-Scan One-Time Satellite Orders (Tab 6 Qualified BUYs)</h3>'
            '<div class="table-wrap"><table>'
            '<thead><tr><th>Stock &amp; Source</th><th>Tab 6 IPS Call</th><th class="num">8% Cap Room</th><th class="num">Live CMP</th><th class="num">Est. Qty</th><th class="num">Exact Cost</th><th>Order &amp; Execute</th></tr></thead>'
            f'<tbody>{"".join(sat_rows_list)}</tbody></table></div>'
        )
    elif round(cfg_sat_pct) > 0 and qual_wl_cnt == 0:
        sat_section_html = (
            '<div class="alert-item" style="margin-top:12px"><strong>B.3 Watchlist Satellite (0 Rs. used):</strong> '
            'No stocks currently pass Tab 6 BUY / ACCUMULATE within your 15–20 stock cap and 8% limit, so 100% shifted cleanly to Kids Goals above. '
            '<a href="/opportunities">Run Market Scan on Tab 6 →</a></div>'
        )
    else:
        sat_section_html = (
            '<div class="alert-item" style="margin-top:12px"><strong>B.3 Watchlist &amp; Market-Scan Satellite (0% active):</strong> '
            '100% of Stock Exits is allocated to Kids Horizon ETFs/MFs. Select <strong>85% Kids + 15% Watchlist/Scan</strong> above if you want Tab 6 qualified <code>BUY</code> stocks (like held compounders below the 8% cap) included in one-time buys.</div>'
        )
    act0 = " active" if round(cfg_sat_pct) == 0 else ""
    act15 = " active" if round(cfg_sat_pct) == 15 else ""
    act25 = " active" if round(cfg_sat_pct) == 25 else ""

    exist_sip_rows_html, sip_cnts = _build_existing_sip_rows(sip_plan)
    stock_sips_all = sip_plan.get("existing_stock_sips") or []
    mf_sips_all = sip_plan.get("existing_mf_sips") or []

    etf_list_all = pa.get("etf_checks") or []
    icici_etf_cnt = sum(1 for e in etf_list_all if _broker_group(e.get("broker", "")) == "ICICI Direct")
    zerodha_etf_cnt = sum(1 for e in etf_list_all if _broker_group(e.get("broker", "")) == "Zerodha")
    etf_rows_html = _build_etf_audit_rows(pa)

    exit_src_note = (
        f"Sample {_inr(ot_budget)} template shown because 0 pending Stock SELLs remain"
        if is_sample_budget
        else f"Funded by {_inr(sell_proceeds_est)} estimated Stock Exits"
    )

    body = f"""
    <div class="page-header">
      <div>
        <h1 class="page-title">7. SIP &amp; Kids Goal Plan (Monthly + One-Time Execution)</h1>
        <p class="page-sub">Step 2 of 2 — Receives Tab 6 qualified Watchlist/Market-Scan picks &amp; ETF iNAV gates, sizing exact Monthly SIPs ({_inr(monthly_surplus)}/mo) and One-Time Buys ({_inr(ot_budget)} stock exits) using live {_e(ref_dt_lbl)} prices.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <a href="/opportunities" class="btn btn-outline">← Step 1: Watchlist &amp; Market Scan</a>
        <a href="https://coin.zerodha.com/funds" target="_blank" rel="noopener" class="btn btn-primary">Open Zerodha Coin ↗</a>
        <a href="https://kite.zerodha.com" target="_blank" rel="noopener" class="btn btn-outline">Open Zerodha Kite ↗</a>
        <a href="/stocks?filter=SELL" class="btn btn-outline">View Stock Exits →</a>
      </div>
    </div>

    <div class="alert-item alert-ok" style="margin-bottom:14px">
      <strong>Budget Fit Check ({_e(ref_dt_lbl)} Live Prices · Driven by Tab 6 Gates):</strong> Monthly SIP Planned <strong>{_inr(monthly_planned_rs)}/mo</strong> (cap {_inr(monthly_surplus)}/mo · buffer {_inr(monthly_remaining_rs)}/mo) + One-Time Buy <strong>{_inr(ot_planned_rs)}</strong> ({_inr(kids_planned_rs)} Kids + {_inr(sat_planned_rs)} Watchlist/Scan · {_e(exit_src_note)} · residual {_inr(ot_remaining_rs)}) = <strong>{_inr(combined_planned_rs)}</strong> combined within <strong>{_inr(combined_budget_rs)}</strong>.
    </div>

    <section class="kpi-grid">
      <div class="kpi-card kpi-tile" role="button" tabindex="0" onclick="jumpToGoalSipPlan()" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();jumpToGoalSipPlan();}}">
        <div class="tile-head"><span class="kpi-label">Monthly SIP Planned</span><span class="tile-arrow">A.1 Plan ↘</span></div>
        <div class="kpi-val">{_inr(monthly_planned_rs)}/mo</div>
        <div class="kpi-note">Budget: {_inr(monthly_surplus)}/mo · Unallocated: {_inr(monthly_remaining_rs)}/mo</div>
      </div>
      <div class="kpi-card kpi-tile" role="button" tabindex="0" onclick="jumpToOneTimePlan()" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();jumpToOneTimePlan();}}">
        <div class="tile-head"><span class="kpi-label">One-Time Stock Exit Plan</span><span class="tile-arrow">B.1 Plan ↘</span></div>
        <div class="kpi-val pos">{_inr(ot_planned_rs)}</div>
        <div class="kpi-note">{_inr(kids_planned_rs)} Kids + {_inr(sat_planned_rs)} Watchlist ({qual_wl_cnt} BUY qual)</div>
      </div>
      <div class="kpi-card kpi-tile kpi-tile-featured" role="button" tabindex="0" onclick="openC3SipFilter('STOP_PAUSE')" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();openC3SipFilter('STOP_PAUSE');}}">
        <div class="tile-head"><span class="kpi-label">Freed From Stop/Pause SIPs</span><span class="tile-arrow">Show List ↘</span></div>
        <div class="kpi-val pos">+{_inr(sip_cnts['freed_sip_rs'])}/mo</div>
        <div class="kpi-note">{sip_cnts['stop_pause_stock_cnt']} Stock + {sip_cnts['stop_all_cnt'] - sip_cnts['stop_stock_cnt']} Weak MF SIPs to redirect</div>
        <div class="tile-sublinks">
          <button type="button" class="tile-mini-pill tile-mini-sell" onclick="event.stopPropagation();openC3SipFilter('STOP')">Stop ({sip_cnts['stop_all_cnt']})</button>
          <button type="button" class="tile-mini-pill tile-mini-trim" onclick="event.stopPropagation();openC3SipFilter('PAUSE')">Pause ({sip_cnts['pause_stock_cnt']})</button>
        </div>
      </div>
      <div class="kpi-card kpi-tile" role="button" tabindex="0" onclick="openC3SipFilter('STOCK_CONTINUE')" onkeydown="if(event.key==='Enter'||event.key===' '){{event.preventDefault();openC3SipFilter('STOCK_CONTINUE');}}">
        <div class="tile-head"><span class="kpi-label">Active Continue SIPs</span><span class="tile-arrow">View Audit ↘</span></div>
        <div class="kpi-val">{sip_cnts['cont_stock_cnt'] + sip_cnts['cont_mf_cnt']}</div>
        <div class="kpi-note">{sip_cnts['cont_stock_cnt']} Quality Stocks/ETFs · {sip_cnts['cont_mf_cnt']} Direct MFs</div>
        <div class="tile-sublinks">
          <button type="button" class="tile-mini-pill tile-mini-buy" onclick="event.stopPropagation();openC3SipFilter('STOCK_CONTINUE')">Stocks ({sip_cnts['cont_stock_cnt']})</button>
          <button type="button" class="tile-mini-pill tile-mini-buy" onclick="event.stopPropagation();openC3SipFilter('MF_CONTINUE')">Direct MFs ({sip_cnts['cont_mf_cnt']})</button>
        </div>
      </div>
    </section>

    <section id="sip-monthly-deploy" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">A. Monthly SIP Deployment ({_inr(monthly_surplus)}/month → Direct MFs &amp; Core ETFs · As of {_e(ref_dt_lbl)})</h2>
          <p class="card-sub">Goal-prioritized monthly SIP deployment · Total Required SIP: {_inr(mf['total_req_sip'])}/mo vs. Budget {_inr(monthly_surplus)}/mo.</p>
        </div>
      </div>
      <h3 style="margin:4px 0 8px;font-size:14.5px">A.1 Goal-by-Goal Monthly SIP Deployment</h3>
      <div class="table-wrap" style="margin-bottom:16px">
        <table>
          <thead><tr><th>Goal</th><th>Status</th><th class="num">Suggested SIP</th><th class="num">Required SIP</th><th>Target Funds / ETFs, Current Price &amp; Est. Qty/Mo</th></tr></thead>
          <tbody>{sip_goal_rows_html}</tbody>
        </table>
      </div>
      <h3 style="margin:0 0 8px;font-size:14.5px">A.2 Consolidated Monthly Order Schedule (Exact Cost at {_e(ref_dt_lbl)} NAV / LTP)</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Instrument &amp; Broker</th><th>Goals Served</th><th class="num">Current NAV / LTP</th><th class="num">Target Allocation</th><th class="num">Exact Cost</th><th class="num">Est. Qty / Month</th><th>Order &amp; Execute</th></tr></thead>
          <tbody>{sched_rows_html}</tbody>
        </table>
      </div>
    </section>

    <section id="sip-one-time-buy" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">B. One-Time Kids Target &amp; Watchlist Lumpsum Plan (Stock Exit Proceeds: {_inr(ot_budget)})</h2>
          <p class="card-sub">Execution guideline: Tab 6 screens ETF iNAV spreads and qualified BUY stocks; Tab 7 deploys settled Stock Exit cash into Kids goals first plus any optional Watchlist/Market-Scan slice below.</p>
        </div>
        <div class="pill-group" title="Choose how Stock Exit proceeds split between Kids Horizon ETFs/MFs and Tab 6 Qualified BUY Stocks">
          <button type="button" class="filter-pill{act0}" onclick="setOneTimeSplit(0, this)">100% Kids Goals</button>
          <button type="button" class="filter-pill{act15}" onclick="setOneTimeSplit(15, this)">85% Kids + 15% Watchlist/Scan</button>
          <button type="button" class="filter-pill{act25}" onclick="setOneTimeSplit(25, this)">75% Kids + 25% Watchlist/Scan</button>
        </div>
      </div>
      <h3 style="margin:4px 0 8px;font-size:14.5px">B.1 Kids Corpus Boost Summary</h3>
      <div class="table-wrap" style="margin-bottom:16px">
        <table>
          <thead><tr><th>Kids / Future Goal</th><th>Horizon</th><th class="num">Existing Corpus</th><th class="num">One-Time Boost</th><th class="num">New Corpus</th><th class="num">Monthly SIP</th></tr></thead>
          <tbody>{ot_goal_rows_html}</tbody>
        </table>
      </div>
      <h3 style="margin:0 0 8px;font-size:14.5px">B.2 Exact Kids Horizon Buy Orders (Tab 6 iNAV-Gated · Budget {_inr(kids_budget_rs)})</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Goal</th><th>Instrument &amp; Broker</th><th class="num">Live Price (NAV / LTP)</th><th class="num">Est. Qty</th><th class="num">Exact Cost</th><th>Order &amp; Execute</th></tr></thead>
          <tbody>{ot_item_rows_html}</tbody>
        </table>
      </div>
      {sat_section_html}
    </section>

    <details id="mf-existing-sips" class="card" open>
      <summary style="cursor:pointer;font-weight:700;font-size:16px">C. Existing Stock &amp; Mutual Fund SIP Audit ({len(stock_sips_all)} Stock SIPs · {len(mf_sips_all)} MF Holdings) ▾</summary>
      <p class="card-sub" style="margin:6px 0 10px">Shows which ongoing Stock &amp; Mutual Fund SIPs to <strong>Continue</strong> vs. <strong>Pause / Stop</strong> so freed monthly cash funds Section A goals.</p>
      <div class="pill-group" style="margin-bottom:10px">
        <button type="button" class="filter-pill active" data-c3f="ALL" onclick="openC3SipFilter('ALL', this, true)">All ({len(stock_sips_all) + len(mf_sips_all)})</button>
        <button type="button" class="filter-pill" data-c3f="STOP_PAUSE" onclick="openC3SipFilter('STOP_PAUSE', this, true)">Stop / Pause ({sip_cnts['stop_pause_all_cnt']})</button>
        <button type="button" class="filter-pill" data-c3f="STOP" onclick="openC3SipFilter('STOP', this, true)">Stop ({sip_cnts['stop_all_cnt']})</button>
        <button type="button" class="filter-pill" data-c3f="PAUSE" onclick="openC3SipFilter('PAUSE', this, true)">Pause ({sip_cnts['pause_stock_cnt']})</button>
        <button type="button" class="filter-pill" data-c3f="STOCK_CONTINUE" onclick="openC3SipFilter('STOCK_CONTINUE', this, true)">Continue Stocks ({sip_cnts['cont_stock_cnt']})</button>
        <button type="button" class="filter-pill" data-c3f="MF_CONTINUE" onclick="openC3SipFilter('MF_CONTINUE', this, true)">Continue Direct MFs ({sip_cnts['cont_mf_cnt']})</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Instrument &amp; Broker</th><th class="num">Current NAV / LTP</th><th class="num">Est. Monthly Outlay</th><th>Monthly Action &amp; Rationale</th></tr></thead>
          <tbody>{exist_sip_rows_html}</tbody>
        </table>
      </div>
    </details>

    <section id="sip-demat-etfs" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">D. Demat ETF Execution Rules (Hold Liquid vs. Route New Buys to Direct MF)</h2>
          <p class="card-sub">Keep liquid ETFs via Limit orders near NSE iNAV and stop adding thin-turnover ETFs (route new passive money to Direct Index Funds instead).</p>
        </div>
      </div>
      <div class="pill-group" style="margin-bottom:10px">
        <button type="button" class="filter-pill active" data-etfbrk="ALL" onclick="filterDematEtfs('ALL', this)">All Brokers ({len(etf_list_all)} ETFs)</button>
        <button type="button" class="filter-pill" data-etfbrk="ICICI Direct" onclick="filterDematEtfs('ICICI Direct', this)">ICICI Direct ({icici_etf_cnt} ETFs)</button>
        <button type="button" class="filter-pill" data-etfbrk="Zerodha" onclick="filterDematEtfs('Zerodha', this)">Zerodha ({zerodha_etf_cnt} ETFs)</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Demat ETF</th><th>Broker / Account</th><th class="num">Value</th><th class="num">LTP</th><th class="num">NSE iNAV</th><th class="num">Prem / Disc</th><th class="num">Bid-Ask Spread</th><th>Execution Guidance</th></tr></thead>
          <tbody>{etf_rows_html}</tbody>
        </table>
      </div>
    </section>
    """
    extra_js = r"""
    function jumpToGoalSipPlan() {
      const el = document.getElementById('sip-monthly-deploy');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function jumpToOneTimePlan() {
      const el = document.getElementById('sip-one-time-buy');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function openC3SipFilter(filterKey, btn, noScroll) {
      const det = document.getElementById('mf-existing-sips');
      if (det) det.open = true;
      document.querySelectorAll('#mf-existing-sips .filter-pill[data-c3f]').forEach(b => {
        b.classList.toggle('active', b === btn || (!btn && b.dataset.c3f === filterKey));
      });
      let vis = 0;
      document.querySelectorAll('tr.exist-sip-row').forEach(row => {
        const sk = row.dataset.sipkind || '';
        const asset = row.dataset.asset || '';
        let show = true;
        if (filterKey === 'STOP_PAUSE') show = (sk === 'STOP' || sk === 'PAUSE');
        else if (filterKey === 'STOP') show = (sk === 'STOP');
        else if (filterKey === 'PAUSE') show = (sk === 'PAUSE');
        else if (filterKey === 'STOCK_CONTINUE') show = (asset === 'STOCK' && sk === 'CONTINUE');
        else if (filterKey === 'MF_CONTINUE') show = (asset === 'MF' && sk === 'CONTINUE');
        row.style.display = show ? '' : 'none';
        if (show) vis += 1;
      });
      const emptyR = document.getElementById('c3-empty-row');
      if (emptyR) emptyR.style.display = vis === 0 ? '' : 'none';
      if (det && !noScroll) {
        det.scrollIntoView({ behavior: 'smooth', block: 'start' });
        det.classList.remove('mf-row-flash');
        void det.offsetWidth;
        det.classList.add('mf-row-flash');
        setTimeout(() => det.classList.remove('mf-row-flash'), 1800);
      }
    }

    function filterDematEtfs(brk, btn) {
      document.querySelectorAll('#sip-demat-etfs .filter-pill[data-etfbrk]').forEach(b => {
        b.classList.toggle('active', b === btn || (!btn && b.dataset.etfbrk === brk));
      });
      let vis = 0;
      document.querySelectorAll('#sip-demat-etfs tr.etf-audit-row').forEach(row => {
        const b = row.dataset.broker || '';
        const show = brk === 'ALL' || b === brk;
        row.style.display = show ? '' : 'none';
        if (show) vis += 1;
      });
      const emptyR = document.getElementById('etf-empty-row');
      if (emptyR) emptyR.style.display = vis === 0 ? '' : 'none';
    }

    async function setOneTimeSplit(pct, btn) {
      if (btn) btn.disabled = true;
      try {
        const res = await fetch('/api/sip-split', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ satellite_pct: pct }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed to update split');
        showToast('Saved One-Time Split (' + (100 - out.one_time_satellite_pct) + '% Kids / ' + out.one_time_satellite_pct + '% Watchlist). Updating...');
        setTimeout(() => window.location.reload(), 300);
      } catch (err) {
        showToast('Split error: ' + err.message, 5000);
        if (btn) btn.disabled = false;
      }
    }
    """
    return _render_shell("SIP & Kids Goal Plan", "sip", ref_dt_lbl, body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def _json_script_safe(obj: object) -> str:
    return json.dumps(obj).replace("</", "<\\/")


def render_settings_page(data: dict) -> str:
    """Page 5: Structured Browser Editor for Investor, Goals, Loans, Children, Broker PANs & Assets."""
    ref_date = data["summary"]["ref_date"]
    cfg_bundle = data.get("config") or {}
    profile = cfg_bundle.get("profile") or {}
    other_assets = cfg_bundle.get("other_assets") or {}

    inv = profile.get("investor", {})
    spouse = profile.get("spouse", {})
    corp_nps = profile.get("corporate_nps", {})
    govt = other_assets.get("fixed_income_govt", {})

    goals = profile.get("goals") or []
    liabilities = profile.get("liabilities") or []
    children = profile.get("children") or []
    buckets = profile.get("broker_tax_buckets") or {
        "ICICI Direct": "Self (Primary PAN)",
        "Zerodha": "Self (Primary PAN)",
    }
    real_estate = other_assets.get("real_estate_and_land") or []
    planned = other_assets.get("planned_purchases") or []
    llm_info = data.get("llm") or {}
    llm_default = str(llm_info.get("default_provider") or "ollama")
    llm_providers = llm_info.get("providers") or []

    llm_default_opts = "".join(
        f'<option value="{_e(p.get("id"))}" {"selected" if str(p.get("id")) == llm_default else ""}>{_e(p.get("label"))} ({_e(p.get("model") or "Auto")})</option>'
        for p in llm_providers
    )
    llm_rows_list: list[str] = []
    for p in llm_providers:
        pid = str(p.get("id") or "")
        kind = str(p.get("kind") or "openai_compat")
        is_ollama = kind == "ollama"
        extra_str = json.dumps(p.get("extra_body") or {})
        key_hint = str(p.get("key_hint") or "")
        has_key = bool(p.get("has_key"))
        if is_ollama:
            avail_m = p.get("available_models") or []
            status_badge = (
                f'<span class="badge badge-hold">Online ({len(avail_m)} models)</span>'
                if avail_m else '<span class="badge badge-trim">Check Local Ollama</span>'
            )
            key_cell = f'{status_badge}<div class="muted" style="font-size:11px">No API key needed</div>'
        else:
            status_badge = (
                f'<span class="badge badge-hold">Key Set ({_e(key_hint)})</span>'
                if has_key else '<span class="badge badge-trim">No Key</span>'
            )
            key_ph = "Leave blank to keep saved key" if has_key else "Paste API key (saved to llm_secrets/)"
            key_cell = (
                f'{status_badge}'
                f'<input type="password" autocomplete="new-password" class="input-sm llm-apikey" '
                f'style="width:100%;min-width:170px;margin-top:4px" placeholder="{key_ph}">'
            )
        llm_rows_list.append(
            f'<tr class="dyn-row llm-row">'
            f'<td><input class="input-sm llm-id" style="width:92px" value="{_e(pid)}" placeholder="e.g. openai">'
            f'<input class="input-sm llm-label" style="width:100%;min-width:140px;margin-top:4px" value="{_e(p.get("label", ""))}" placeholder="Display label"></td>'
            f'<td><select class="input-sm llm-kind">'
            f'<option value="openai_compat" {"selected" if not is_ollama else ""}>OpenAI / Online</option>'
            f'<option value="ollama" {"selected" if is_ollama else ""}>Local Ollama</option>'
            f'</select><div style="margin-top:4px"><label class="muted" style="font-size:11px">'
            f'<input type="checkbox" class="llm-enabled" {"checked" if p.get("enabled", True) else ""}> Enabled</label></div></td>'
            f'<td><input class="input-sm llm-endpoint" style="width:100%;min-width:210px" value="{_e(p.get("endpoint", ""))}" placeholder="https://api.openai.com/v1/chat/completions">'
            f'<input class="input-sm llm-extra" style="width:100%;min-width:210px;margin-top:4px;font-family:monospace;font-size:11px" value="{_e(extra_str)}" placeholder="{{}}"></td>'
            f'<td><input class="input-sm llm-model" style="width:140px" value="{_e(p.get("model", ""))}" placeholder="model id">'
            f'<div style="display:flex;gap:4px;margin-top:4px">'
            f'<input class="input-sm llm-authhdr" style="width:110px" value="{_e(p.get("auth_header", ""))}" placeholder="Authorization">'
            f'<input class="input-sm llm-authpfx" style="width:68px" value="{_e(p.get("auth_prefix", ""))}" placeholder="Bearer ">'
            f'</div></td>'
            f'<td><input type="hidden" class="llm-secfile" value="{_e(p.get("secret_file", ""))}">'
            f'<input type="hidden" class="llm-envvar" value="{_e(p.get("env_var", ""))}">{key_cell}</td>'
            f'<td><div class="action-btns">'
            f'<button type="button" class="btn-xs btn-coin" onclick="testLlmProviderRow(this)">Test</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button>'
            f'</div><div class="muted llm-test-out" style="font-size:11px;margin-top:4px"></div></td>'
            f'</tr>'
        )
    llm_rows_html = "".join(llm_rows_list)

    goal_rows_html = "".join(
        f'<tr class="dyn-row goal-row">'
        f'<td><input class="input-sm g-label" style="width:100%;min-width:170px" placeholder="Goal name (e.g. Retirement)" value="{_e(g.get("label", ""))}">'
        f'<input type="hidden" class="g-id" value="{_e(g.get("id", ""))}"></td>'
        f'<td><input type="number" class="input-sm g-year" style="width:76px" value="{_e(g.get("target_year", 2035))}"></td>'
        f'<td><input type="number" class="input-sm g-amt" style="width:115px" value="{_e(g.get("target_amount_today", 0))}"></td>'
        f'<td><input type="number" step="0.1" class="input-sm g-inf" style="width:68px" value="{_e(g.get("inflation_pct", 7.0))}"></td>'
        f'<td><input type="number" class="input-sm g-prio" style="width:56px" value="{_e(g.get("priority", idx + 1))}"></td>'
        f'<td><input type="number" class="input-sm g-corp" style="width:105px" value="{_e(g.get("assigned_corpus", 0))}"></td>'
        f'<td><input class="input-sm g-fund" style="width:100%;min-width:190px" placeholder="Preferred Direct MF" value="{_e(g.get("preferred_fund", ""))}"></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for idx, g in enumerate(goals)
    )

    liab_rows_html = "".join(
        f'<tr class="dyn-row liab-row">'
        f'<td><input class="input-sm l-lender" style="width:100%;min-width:160px" placeholder="Loan / Lender" value="{_e(lb.get("lender", ""))}">'
        f'<input type="hidden" class="l-id" value="{_e(lb.get("id", ""))}"></td>'
        f'<td><input type="number" class="input-sm l-prin" style="width:120px" value="{_e(lb.get("outstanding_principal", 0))}"></td>'
        f'<td><input type="number" step="0.05" class="input-sm l-rate" style="width:76px" value="{_e(lb.get("interest_rate_pct", 8.5))}"></td>'
        f'<td><input type="number" class="input-sm l-months" style="width:80px" value="{_e(lb.get("remaining_months", 0))}"></td>'
        f'<td><input type="number" class="input-sm l-part" style="width:110px" value="{_e(lb.get("planned_part_payment", 0))}"></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for lb in liabilities
    )

    child_rows_html = "".join(
        f'<tr class="dyn-row child-row">'
        f'<td><input class="input-sm c-label" style="width:100%;min-width:140px" placeholder="Child label" value="{_e(ch.get("label", ""))}">'
        f'<input type="hidden" class="c-id" value="{_e(ch.get("id", ""))}"></td>'
        f'<td><input class="input-sm c-dob" style="width:105px" placeholder="YYYY or YYYY-MM-DD" value="{_e(ch.get("dob", ""))}"></td>'
        f'<td><select class="input-sm c-gender"><option value="female" {"selected" if str(ch.get("gender", "")).lower() == "female" else ""}>female</option><option value="male" {"selected" if str(ch.get("gender", "")).lower() == "male" else ""}>male</option><option value="other" {"selected" if str(ch.get("gender", "")).lower() not in ("female", "male") else ""}>other</option></select></td>'
        f'<td><select class="input-sm c-ssy"><option value="false" {"selected" if not ch.get("ssy_eligible") else ""}>No</option><option value="true" {"selected" if ch.get("ssy_eligible") else ""}>Yes</option></select></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for ch in children
    )

    bucket_rows_html = "".join(
        f'<tr class="dyn-row bucket-row">'
        f'<td><input class="input-sm b-broker" style="width:100%;min-width:160px" placeholder="e.g. Zerodha or Zerodha (SPOUSE02)" value="{_e(brk)}"></td>'
        f'<td><input class="input-sm b-pan" list="tax-bucket-presets" style="width:100%;min-width:240px" placeholder="Self (Primary PAN) or Spouse (Separate Tax Bucket)" value="{_e(pan_lbl)}"></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for brk, pan_lbl in buckets.items()
    )

    re_rows_html = "".join(
        f'<tr class="dyn-row re-row">'
        f'<td><input class="input-sm r-name" style="width:100%;min-width:160px" placeholder="Property / Land name" value="{_e(re_item.get("name", ""))}"></td>'
        f'<td><select class="input-sm r-type"><option value="self_occupied" {"selected" if re_item.get("type") == "self_occupied" else ""}>self_occupied</option><option value="investment_land" {"selected" if re_item.get("type") != "self_occupied" else ""}>investment_land</option></select></td>'
        f'<td><input class="input-sm r-pdate" style="width:110px" placeholder="YYYY-MM-DD" value="{_e(re_item.get("purchase_date", ""))}"></td>'
        f'<td><input type="number" class="input-sm r-pval" style="width:115px" value="{_e(re_item.get("purchase_value", 0))}"></td>'
        f'<td><input type="number" class="input-sm r-cval" style="width:115px" value="{_e(re_item.get("current_est_value", 0))}"></td>'
        f'<td><input type="number" class="input-sm r-exit" style="width:82px" placeholder="Optional" value="{_e(re_item.get("target_exit_year") or "")}"></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for re_item in real_estate
    )

    plan_rows_html = "".join(
        f'<tr class="dyn-row plan-row">'
        f'<td><input class="input-sm p-name" style="width:100%;min-width:170px" placeholder="Planned purchase" value="{_e(pl.get("name", ""))}"></td>'
        f'<td><input class="input-sm p-date" style="width:115px" placeholder="YYYY-MM-DD" value="{_e(pl.get("target_date", ""))}"></td>'
        f'<td><input type="number" class="input-sm p-cost" style="width:115px" value="{_e(pl.get("estimated_cost", 0))}"></td>'
        f'<td><input class="input-sm p-src" style="width:100%;min-width:130px" placeholder="Funding goal id" value="{_e(pl.get("funding_source", ""))}"></td>'
        f'<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>'
        f'</tr>'
        for pl in planned
    )

    profile_json_pretty = json.dumps(profile, indent=2)
    assets_json_pretty = json.dumps(other_assets, indent=2)

    body = f"""
    <datalist id="tax-bucket-presets">
      <option value="Self (Primary PAN)"></option>
      <option value="Spouse (Separate Tax Bucket)"></option>
      <option value="Spouse (Wife PAN - Separate Tax Bucket)"></option>
    </datalist>
    <script id="cfg-base-profile" type="application/json">{_json_script_safe(profile)}</script>
    <script id="cfg-base-assets" type="application/json">{_json_script_safe(other_assets)}</script>

    <div class="page-header">
      <div>
        <h1 class="page-title">5. Profile, Goals &amp; Account Settings</h1>
        <p class="page-sub">Edit every investor setting, goal, loan, child, broker PAN mapping, and asset using simple text boxes — add or remove rows in each section.</p>
      </div>
      <button type="button" class="btn btn-primary" onclick="saveAllSettings()">Save All Settings</button>
    </div>

    <div class="grid-2">
      <section class="card">
        <div class="card-header"><h2 class="card-title">Investor &amp; Tax Settings (Primary PAN)</h2></div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:10px">
          <label class="muted">Name<br><input id="inv-name" class="input-sm" style="width:100%" value="{_e(inv.get('name', ''))}"></label>
          <label class="muted">DOB (YYYY-MM-DD)<br><input id="inv-dob" class="input-sm" style="width:100%" value="{_e(inv.get('dob', '1985-01-01'))}"></label>
          <label class="muted">Retirement Age<br><input id="inv-ret" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('retirement_age', 60))}"></label>
          <label class="muted">Monthly Surplus (Rs.)<br><input id="inv-surplus" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('monthly_surplus', 0))}"></label>
          <label class="muted">Tax Regime<br>
            <select id="inv-regime" class="input-sm" style="width:100%">
              <option value="new" {'selected' if str(inv.get('tax_regime', 'new')).lower() == 'new' else ''}>new</option>
              <option value="old" {'selected' if str(inv.get('tax_regime', 'new')).lower() == 'old' else ''}>old</option>
            </select>
          </label>
          <label class="muted">Tax Slab %<br><input id="inv-slab" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('tax_slab_pct', 30))}"></label>
          <label class="muted">Annual LTCG Exempt (Rs.)<br><input id="inv-ltcg" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('annual_ltcg_exempt_limit', 125000))}"></label>
          <label class="muted">Emergency Buffer Target (Rs.)<br><input id="inv-emerg" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('min_emergency_buffer', 1000000))}"></label>
          <label class="muted">Liquid Cash / Savings (Rs.)<br><input id="inv-cash" type="number" class="input-sm" style="width:100%" value="{_e(inv.get('liquid_cash_and_savings', 0))}"></label>
          <label class="muted">Corporate NPS Enrolled<br>
            <select id="nps-enrolled" class="input-sm" style="width:100%">
              <option value="false" {'selected' if not corp_nps.get('enrolled') else ''}>No (Remind Apr–May)</option>
              <option value="true" {'selected' if corp_nps.get('enrolled') else ''}>Yes</option>
            </select>
          </label>
        </div>
      </section>

      <section class="card">
        <div class="card-header"><h2 class="card-title">Spouse PAN &amp; Govt Fixed Income Balances</h2></div>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:10px">
          <label class="muted">Spouse Independent Income<br>
            <select id="sp-indep" class="input-sm" style="width:100%">
              <option value="false" {'selected' if not spouse.get('has_independent_income') else ''}>No</option>
              <option value="true" {'selected' if spouse.get('has_independent_income') else ''}>Yes</option>
            </select>
          </label>
          <label class="muted">Spouse Tax Slab %<br><input id="sp-slab" type="number" class="input-sm" style="width:100%" value="{_e(spouse.get('tax_slab_pct', 0))}"></label>
          <label class="muted">Spouse Liquid Cash (Rs.)<br><input id="sp-cash" type="number" class="input-sm" style="width:100%" value="{_e(spouse.get('liquid_cash_and_savings', 0))}"></label>
          <label class="muted">EPF Balance (Rs.)<br><input id="g-epf" type="number" class="input-sm" style="width:100%" value="{_e(govt.get('epf_balance', 0))}"></label>
          <label class="muted">PPF Balance (Rs.)<br><input id="g-ppf" type="number" class="input-sm" style="width:100%" value="{_e(govt.get('ppf_balance', 0))}"></label>
          <label class="muted">NPS Balance (Rs.)<br><input id="g-nps" type="number" class="input-sm" style="width:100%" value="{_e(govt.get('nps_balance', 0))}"></label>
          <label class="muted">SSY Balance (Rs.)<br><input id="g-ssy" type="number" class="input-sm" style="width:100%" value="{_e(govt.get('ssy_balance', 0))}"></label>
        </div>
        <p class="muted" style="margin-top:10px">Tip: Leave Govt balances 0 here if you already upload them in <code>data/inbox/other_investments.csv</code> to avoid double-counting.</p>
      </section>
    </div>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Financial Goals</h2>
          <p class="card-sub">Edit life goals, target year, today's cost, inflation, priority rank, assigned corpus, and preferred Direct MF scheme.</p>
        </div>
        <button type="button" class="btn btn-outline" onclick="addGoalRow()">+ Add Goal</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Goal Label</th><th>Target Year</th><th>Amount Today (Rs.)</th><th>Inflation %</th><th>Priority</th><th>Assigned Corpus (Rs.)</th><th>Preferred Direct MF</th><th></th></tr></thead>
          <tbody id="goals-tbody">{goal_rows_html}</tbody>
        </table>
      </div>
    </section>

    <div class="grid-2">
      <section class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Liabilities &amp; Loans</h2>
            <p class="card-sub">Home loans, car loans, or other debt used for idle-liquidity prepayment checks.</p>
          </div>
          <button type="button" class="btn btn-outline" onclick="addLiabilityRow()">+ Add Loan</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Lender / Loan</th><th>Principal (Rs.)</th><th>Rate %</th><th>Months Left</th><th>Planned Prepay</th><th></th></tr></thead>
            <tbody id="liab-tbody">{liab_rows_html}</tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Broker &amp; Account PAN Mapping</h2>
            <p class="card-sub">Map broker accounts (e.g. <code>ICICI Direct</code>, <code>Zerodha</code>, <code>Zerodha (SELF01)</code>, <code>Zerodha (SPOUSE02)</code>) to PAN tax buckets.</p>
          </div>
          <button type="button" class="btn btn-outline" onclick="addBucketRow()">+ Add Broker Mapping</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Broker / Account Name</th><th>Tax Bucket Label</th><th></th></tr></thead>
            <tbody id="bucket-tbody">{bucket_rows_html}</tbody>
          </table>
        </div>
      </section>
    </div>

    <div class="grid-2">
      <section class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Children Accounts</h2>
            <p class="card-sub">Used for Sec 64(1A) clubbing rules &amp; SSY eligibility checks (optional).</p>
          </div>
          <button type="button" class="btn btn-outline" onclick="addChildRow()">+ Add Child</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Name / Label</th><th>DOB / Year</th><th>Gender</th><th>SSY Eligible</th><th></th></tr></thead>
            <tbody id="child-tbody">{child_rows_html}</tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Planned Purchases (Next 24 Months)</h2>
            <p class="card-sub">Large upcoming expenses reserved from idle cash before equity deployment.</p>
          </div>
          <button type="button" class="btn btn-outline" onclick="addPlannedRow()">+ Add Planned Purchase</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Purchase Name</th><th>Target Date</th><th>Est. Cost (Rs.)</th><th>Funding Source</th><th></th></tr></thead>
            <tbody id="plan-tbody">{plan_rows_html}</tbody>
          </table>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Real Estate &amp; Land</h2>
          <p class="card-sub">Track self-occupied property and investment land for illiquidity cap &amp; net worth calculations.</p>
        </div>
        <button type="button" class="btn btn-outline" onclick="addRealEstateRow()">+ Add Property / Land</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Property Name</th><th>Type</th><th>Purchase Date</th><th>Purchase Value</th><th>Current Est. Value</th><th>Exit Year</th><th></th></tr></thead>
          <tbody id="re-tbody">{re_rows_html}</tbody>
        </table>
      </div>
    </section>

    <section id="llm-providers" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">AI / LLM Providers &amp; Online APIs (Gnani · OpenAI · Ollama · Custom)</h2>
          <p class="card-sub">Configure multiple online OpenAI-compatible endpoints and local Ollama. API keys are stored strictly in local <code>llm_secrets/</code> (gitignored) and are never sent back to the browser.</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <label class="muted" style="font-size:12px">Default Engine:
            <select id="llm-default-provider" class="input-sm">{llm_default_opts}</select>
          </label>
          <button type="button" class="btn btn-outline" onclick="addLlmProviderRow()">+ Add LLM Provider</button>
          <button type="button" class="btn btn-primary" onclick="saveLlmProviders()">Save LLM Providers</button>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>ID &amp; Label</th><th>Type</th><th>Endpoint &amp; Extra JSON</th><th>Model &amp; Auth Header</th><th>API Key (Write-Only → llm_secrets/)</th><th>Test / Remove</th></tr></thead>
          <tbody id="llm-tbody">{llm_rows_html}</tbody>
        </table>
      </div>
    </section>

    <div style="display:flex;justify-content:flex-end;gap:10px;margin-bottom:18px">
      <button type="button" class="btn btn-primary" onclick="saveAllSettings()">Save All Settings</button>
    </div>

    <section id="web-auth-security" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Web Dashboard Login &amp; Security</h2>
          <p class="card-sub">Protect LAN / browser access with a password stored locally as a PBKDF2-SHA256 hash inside <code>llm_secrets/web_auth.json</code> (never committed to Git).</p>
        </div>
        <span class="badge {"badge-hold" if (data.get("auth") or {}).get("enabled") else "badge-trim"}">{"Protected by Login" if (data.get("auth") or {}).get("enabled") else "Open (No Password Set)"}</span>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <label class="muted">Username<br><input id="auth-user" class="input-sm" value="{_e((data.get("auth") or {}).get("username", "admin"))}" style="min-width:150px"></label>
        {('<label class="muted">Current Password<br><input id="auth-cur-pw" type="password" class="input-sm" placeholder="Current password" style="min-width:170px"></label>' if (data.get("auth") or {}).get("enabled") else '<input id="auth-cur-pw" type="hidden" value="">')}
        <label class="muted">New Password (&ge; 6 chars)<br><input id="auth-new-pw" type="password" class="input-sm" placeholder="New password" style="min-width:180px"></label>
        <button type="button" class="btn btn-primary" onclick="saveWebAuth(true)">{"Update Login Password" if (data.get("auth") or {}).get("enabled") else "Enable Login Protection"}</button>
        {('<button type="button" class="btn btn-outline" onclick="saveWebAuth(false)">Disable Login</button>' if (data.get("auth") or {}).get("enabled") else '')}
      </div>
    </section>

    <details class="card">
      <summary style="cursor:pointer;font-weight:600;color:var(--muted)">Advanced: View / Save Raw JSON Config (Optional)</summary>
      <div class="grid-2" style="margin-top:12px;margin-bottom:0">
        <div>
          <label class="muted"><strong>user_profile.json</strong></label>
          <textarea id="raw-profile-json" style="width:100%;min-height:260px;font-family:monospace;font-size:12px;padding:10px;border:1px solid var(--border);border-radius:8px;margin-top:6px">{_e(profile_json_pretty)}</textarea>
        </div>
        <div>
          <label class="muted"><strong>other_assets.json</strong></label>
          <textarea id="raw-assets-json" style="width:100%;min-height:260px;font-family:monospace;font-size:12px;padding:10px;border:1px solid var(--border);border-radius:8px;margin-top:6px">{_e(assets_json_pretty)}</textarea>
        </div>
      </div>
      <div style="margin-top:10px;text-align:right">
        <button type="button" class="btn btn-dark" onclick="saveRawJson()">Save Raw JSON</button>
      </div>
    </details>
    """

    extra_js = r"""
    function _slugify(txt, prefix) {
      const s = String(txt || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
      return s || (prefix + '_' + Date.now());
    }

    function addGoalRow() {
      const tb = document.getElementById('goals-tbody');
      const prio = tb.querySelectorAll('tr').length + 1;
      const tr = document.createElement('tr');
      tr.className = 'dyn-row goal-row';
      tr.innerHTML =
        '<td><input class="input-sm g-label" style="width:100%;min-width:170px" placeholder="Goal name (e.g. Retirement)">' +
        '<input type="hidden" class="g-id" value=""></td>' +
        '<td><input type="number" class="input-sm g-year" style="width:76px" value="2035"></td>' +
        '<td><input type="number" class="input-sm g-amt" style="width:115px" value="1000000"></td>' +
        '<td><input type="number" step="0.1" class="input-sm g-inf" style="width:68px" value="7.0"></td>' +
        '<td><input type="number" class="input-sm g-prio" style="width:56px" value="' + prio + '"></td>' +
        '<td><input type="number" class="input-sm g-corp" style="width:105px" value="0"></td>' +
        '<td><input class="input-sm g-fund" style="width:100%;min-width:190px" placeholder="Preferred Direct MF"></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    function addLiabilityRow() {
      const tb = document.getElementById('liab-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row liab-row';
      tr.innerHTML =
        '<td><input class="input-sm l-lender" style="width:100%;min-width:160px" placeholder="Loan / Lender">' +
        '<input type="hidden" class="l-id" value=""></td>' +
        '<td><input type="number" class="input-sm l-prin" style="width:120px" value="0"></td>' +
        '<td><input type="number" step="0.05" class="input-sm l-rate" style="width:76px" value="8.5"></td>' +
        '<td><input type="number" class="input-sm l-months" style="width:80px" value="60"></td>' +
        '<td><input type="number" class="input-sm l-part" style="width:110px" value="0"></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    function addBucketRow() {
      const tb = document.getElementById('bucket-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row bucket-row';
      tr.innerHTML =
        '<td><input class="input-sm b-broker" style="width:100%;min-width:160px" placeholder="e.g. Zerodha (SPOUSE02)"></td>' +
        '<td><input class="input-sm b-pan" list="tax-bucket-presets" style="width:100%;min-width:240px" placeholder="Self (Primary PAN) or Spouse (Separate Tax Bucket)"></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    function addChildRow() {
      const tb = document.getElementById('child-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row child-row';
      tr.innerHTML =
        '<td><input class="input-sm c-label" style="width:100%;min-width:140px" placeholder="Child label">' +
        '<input type="hidden" class="c-id" value=""></td>' +
        '<td><input class="input-sm c-dob" style="width:105px" placeholder="YYYY or YYYY-MM-DD" value="2020"></td>' +
        '<td><select class="input-sm c-gender"><option value="female">female</option><option value="male">male</option><option value="other">other</option></select></td>' +
        '<td><select class="input-sm c-ssy"><option value="false">No</option><option value="true">Yes</option></select></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    function addPlannedRow() {
      const tb = document.getElementById('plan-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row plan-row';
      tr.innerHTML =
        '<td><input class="input-sm p-name" style="width:100%;min-width:170px" placeholder="Planned purchase"></td>' +
        '<td><input class="input-sm p-date" style="width:115px" placeholder="YYYY-MM-DD" value="2028-01-01"></td>' +
        '<td><input type="number" class="input-sm p-cost" style="width:115px" value="0"></td>' +
        '<td><input class="input-sm p-src" style="width:100%;min-width:130px" placeholder="Funding goal id"></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    function addRealEstateRow() {
      const tb = document.getElementById('re-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row re-row';
      tr.innerHTML =
        '<td><input class="input-sm r-name" style="width:100%;min-width:160px" placeholder="Property / Land name"></td>' +
        '<td><select class="input-sm r-type"><option value="self_occupied">self_occupied</option><option value="investment_land">investment_land</option></select></td>' +
        '<td><input class="input-sm r-pdate" style="width:110px" placeholder="YYYY-MM-DD" value="2020-01-01"></td>' +
        '<td><input type="number" class="input-sm r-pval" style="width:115px" value="0"></td>' +
        '<td><input type="number" class="input-sm r-cval" style="width:115px" value="0"></td>' +
        '<td><input type="number" class="input-sm r-exit" style="width:82px" placeholder="Optional"></td>' +
        '<td><button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button></td>';
      tb.appendChild(tr);
    }

    async function postConfig(profileObj, assetsObj) {
      showToast('Saving configuration...');
      const res = await fetch('/api/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile: profileObj, other_assets: assetsObj }),
      });
      const out = await res.json();
      if (!res.ok || !out.ok) throw new Error(out.error || 'Save failed');
      showToast('Saved! Reloading dashboard...');
      setTimeout(() => window.location.href = '/', 600);
    }

    async function saveAllSettings() {
      try {
        const profile = JSON.parse(document.getElementById('cfg-base-profile').textContent || '{}');
        const assets = JSON.parse(document.getElementById('cfg-base-assets').textContent || '{}');

        profile.investor = profile.investor || {};
        profile.investor.name = document.getElementById('inv-name').value.trim();
        profile.investor.dob = document.getElementById('inv-dob').value.trim();
        profile.investor.retirement_age = parseFloat(document.getElementById('inv-ret').value || '60');
        profile.investor.monthly_surplus = parseFloat(document.getElementById('inv-surplus').value || '0');
        profile.investor.tax_regime = document.getElementById('inv-regime').value.trim() || 'new';
        profile.investor.tax_slab_pct = parseFloat(document.getElementById('inv-slab').value || '30');
        profile.investor.annual_ltcg_exempt_limit = parseFloat(document.getElementById('inv-ltcg').value || '125000');
        profile.investor.min_emergency_buffer = parseFloat(document.getElementById('inv-emerg').value || '1000000');
        profile.investor.liquid_cash_and_savings = parseFloat(document.getElementById('inv-cash').value || '0');

        profile.corporate_nps = profile.corporate_nps || {};
        profile.corporate_nps.enrolled = document.getElementById('nps-enrolled').value === 'true';

        profile.spouse = profile.spouse || {};
        profile.spouse.has_independent_income = document.getElementById('sp-indep').value === 'true';
        profile.spouse.tax_slab_pct = parseFloat(document.getElementById('sp-slab').value || '0');
        profile.spouse.liquid_cash_and_savings = parseFloat(document.getElementById('sp-cash').value || '0');

        profile.goals = Array.from(document.querySelectorAll('#goals-tbody tr.goal-row')).map(tr => {
          const label = tr.querySelector('.g-label').value.trim();
          const gid = tr.querySelector('.g-id').value.trim() || _slugify(label, 'goal');
          return {
            id: gid,
            label,
            target_year: parseInt(tr.querySelector('.g-year').value || '2035', 10),
            target_amount_today: parseFloat(tr.querySelector('.g-amt').value || '0'),
            inflation_pct: parseFloat(tr.querySelector('.g-inf').value || '7.0'),
            priority: parseInt(tr.querySelector('.g-prio').value || '1', 10),
            assigned_corpus: parseFloat(tr.querySelector('.g-corp').value || '0'),
            preferred_fund: tr.querySelector('.g-fund').value.trim(),
          };
        }).filter(g => g.label);

        profile.liabilities = Array.from(document.querySelectorAll('#liab-tbody tr.liab-row')).map(tr => {
          const lender = tr.querySelector('.l-lender').value.trim();
          const lid = tr.querySelector('.l-id').value.trim() || _slugify(lender, 'loan');
          return {
            id: lid,
            lender,
            outstanding_principal: parseFloat(tr.querySelector('.l-prin').value || '0'),
            interest_rate_pct: parseFloat(tr.querySelector('.l-rate').value || '0'),
            remaining_months: parseInt(tr.querySelector('.l-months').value || '0', 10),
            planned_part_payment: parseFloat(tr.querySelector('.l-part').value || '0'),
          };
        }).filter(lb => lb.lender);

        profile.children = Array.from(document.querySelectorAll('#child-tbody tr.child-row')).map(tr => {
          const label = tr.querySelector('.c-label').value.trim();
          const cid = tr.querySelector('.c-id').value.trim() || _slugify(label, 'child');
          const dobRaw = tr.querySelector('.c-dob').value.trim();
          const dobVal = /^\d{4}$/.test(dobRaw) ? parseInt(dobRaw, 10) : dobRaw;
          return {
            id: cid,
            label,
            dob: dobVal,
            gender: tr.querySelector('.c-gender').value,
            ssy_eligible: tr.querySelector('.c-ssy').value === 'true',
          };
        }).filter(ch => ch.label);

        const buckets = {};
        document.querySelectorAll('#bucket-tbody tr.bucket-row').forEach(tr => {
          const brk = tr.querySelector('.b-broker').value.trim();
          const pan = tr.querySelector('.b-pan').value.trim();
          if (brk && pan) buckets[brk] = pan;
        });
        profile.broker_tax_buckets = buckets;

        assets.fixed_income_govt = assets.fixed_income_govt || {};
        assets.fixed_income_govt.epf_balance = parseFloat(document.getElementById('g-epf').value || '0');
        assets.fixed_income_govt.ppf_balance = parseFloat(document.getElementById('g-ppf').value || '0');
        assets.fixed_income_govt.nps_balance = parseFloat(document.getElementById('g-nps').value || '0');
        assets.fixed_income_govt.ssy_balance = parseFloat(document.getElementById('g-ssy').value || '0');

        assets.real_estate_and_land = Array.from(document.querySelectorAll('#re-tbody tr.re-row')).map(tr => {
          const name = tr.querySelector('.r-name').value.trim();
          const exitRaw = tr.querySelector('.r-exit').value.trim();
          return {
            name,
            type: tr.querySelector('.r-type').value,
            purchase_date: tr.querySelector('.r-pdate').value.trim(),
            purchase_value: parseFloat(tr.querySelector('.r-pval').value || '0'),
            current_est_value: parseFloat(tr.querySelector('.r-cval').value || '0'),
            target_exit_year: exitRaw ? parseInt(exitRaw, 10) : null,
          };
        }).filter(r => r.name);

        assets.planned_purchases = Array.from(document.querySelectorAll('#plan-tbody tr.plan-row')).map(tr => {
          const name = tr.querySelector('.p-name').value.trim();
          return {
            name,
            target_date: tr.querySelector('.p-date').value.trim(),
            estimated_cost: parseFloat(tr.querySelector('.p-cost').value || '0'),
            funding_source: tr.querySelector('.p-src').value.trim(),
          };
        }).filter(p => p.name);

        await postConfig(profile, assets);
      } catch (err) {
        showToast('Save error: ' + err.message, 6000);
      }
    }

    async function saveRawJson() {
      try {
        const profile = JSON.parse(document.getElementById('raw-profile-json').value);
        const assets = JSON.parse(document.getElementById('raw-assets-json').value);
        await postConfig(profile, assets);
      } catch (err) {
        showToast('JSON parse/save error: ' + err.message, 6000);
      }
    }

    function addLlmProviderRow() {
      const tb = document.getElementById('llm-tbody');
      const tr = document.createElement('tr');
      tr.className = 'dyn-row llm-row';
      tr.innerHTML =
        '<td><input class="input-sm llm-id" style="width:92px" placeholder="custom_llm">' +
        '<input class="input-sm llm-label" style="width:100%;min-width:140px;margin-top:4px" placeholder="Custom OpenAI-Compat LLM"></td>' +
        '<td><select class="input-sm llm-kind"><option value="openai_compat" selected>OpenAI / Online</option><option value="ollama">Local Ollama</option></select>' +
        '<div style="margin-top:4px"><label class="muted" style="font-size:11px"><input type="checkbox" class="llm-enabled" checked> Enabled</label></div></td>' +
        '<td><input class="input-sm llm-endpoint" style="width:100%;min-width:210px" placeholder="https://api.example.com/v1/chat/completions">' +
        '<input class="input-sm llm-extra" style="width:100%;min-width:210px;margin-top:4px;font-family:monospace;font-size:11px" value="{}" placeholder="{}"></td>' +
        '<td><input class="input-sm llm-model" style="width:140px" placeholder="model-name">' +
        '<div style="display:flex;gap:4px;margin-top:4px">' +
        '<input class="input-sm llm-authhdr" style="width:110px" value="Authorization" placeholder="Authorization">' +
        '<input class="input-sm llm-authpfx" style="width:68px" value="Bearer " placeholder="Bearer ">' +
        '</div></td>' +
        '<td><input type="hidden" class="llm-secfile" value=""><input type="hidden" class="llm-envvar" value="">' +
        '<input type="password" autocomplete="new-password" class="input-sm llm-apikey" style="width:100%;min-width:170px" placeholder="Paste API key (saved to llm_secrets/)"></td>' +
        '<td><div class="action-btns">' +
        '<button type="button" class="btn-xs btn-coin" onclick="testLlmProviderRow(this)">Test</button>' +
        '<button type="button" class="btn-xs btn-copy" onclick="this.closest(\'tr\').remove()">Remove</button>' +
        '</div><div class="muted llm-test-out" style="font-size:11px;margin-top:4px"></div></td>';
      tb.appendChild(tr);
    }

    function _collectLlmProvidersPayload() {
      const providers = Array.from(document.querySelectorAll('#llm-tbody tr.llm-row')).map(tr => {
        const extraTxt = (tr.querySelector('.llm-extra')?.value || '{}').trim();
        let extraObj = {};
        if (extraTxt) extraObj = JSON.parse(extraTxt);
        const keyInp = tr.querySelector('.llm-apikey');
        return {
          id: tr.querySelector('.llm-id').value.trim().toLowerCase(),
          label: tr.querySelector('.llm-label').value.trim(),
          kind: tr.querySelector('.llm-kind').value,
          enabled: Boolean(tr.querySelector('.llm-enabled')?.checked),
          endpoint: tr.querySelector('.llm-endpoint').value.trim(),
          model: tr.querySelector('.llm-model').value.trim(),
          auth_header: tr.querySelector('.llm-authhdr').value.trim(),
          auth_prefix: tr.querySelector('.llm-authpfx').value,
          secret_file: tr.querySelector('.llm-secfile')?.value.trim() || '',
          env_var: tr.querySelector('.llm-envvar')?.value.trim() || '',
          extra_body: extraObj,
          api_key: keyInp ? keyInp.value.trim() : '',
        };
      }).filter(p => p.id);
      const defEl = document.getElementById('llm-default-provider');
      return {
        default_provider: defEl ? defEl.value : 'ollama',
        providers,
      };
    }

    async function saveLlmProviders(silent = false) {
      try {
        const payload = _collectLlmProvidersPayload();
        const res = await fetch('/api/llm-config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed to save LLM config');
        localStorage.removeItem('pa_llm_choice');
        if (!silent) {
          showToast('Saved LLM providers & secrets safely to llm_secrets/. Reloading...');
          setTimeout(() => window.location.reload(), 500);
        }
        return true;
      } catch (err) {
        showToast('LLM save error: ' + err.message, 6000);
        return false;
      }
    }

    async function testLlmProviderRow(btn) {
      const tr = btn.closest('tr.llm-row');
      const pid = tr?.querySelector('.llm-id')?.value.trim().toLowerCase();
      const model = tr?.querySelector('.llm-model')?.value.trim() || '';
      const outEl = tr?.querySelector('.llm-test-out');
      if (!pid) return;
      btn.disabled = true;
      const orig = btn.textContent;
      btn.textContent = 'Testing...';
      if (outEl) outEl.textContent = 'Saving & testing...';
      try {
        const savedOk = await saveLlmProviders(true);
        if (!savedOk) throw new Error('Save failed before test');
        const res = await fetch('/api/llm-config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'test', provider: pid, model: model || null }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Connection failed');
        if (outEl) outEl.innerHTML = '<span class="pos">OK (' + out.latency_ms + 'ms): ' + _escHtml(out.reply || out.model) + '</span>';
        showToast(pid + ' connected (' + out.latency_ms + 'ms)');
      } catch (err) {
        if (outEl) outEl.innerHTML = '<span class="neg">' + _escHtml(err.message) + '</span>';
        showToast('Test failed: ' + err.message, 6000);
      } finally {
        btn.disabled = false;
        btn.textContent = orig;
      }
    }

    async function saveWebAuth(enableLogin) {
      const username = (document.getElementById('auth-user')?.value || 'admin').trim();
      const current_password = document.getElementById('auth-cur-pw')?.value || '';
      const new_password = document.getElementById('auth-new-pw')?.value || '';
      if (enableLogin && new_password.length < 6) {
        showToast('Password must be at least 6 characters.', 5000);
        return;
      }
      try {
        const res = await fetch('/api/auth/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: Boolean(enableLogin), username, current_password, new_password }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed to update login settings');
        showToast(out.enabled ? 'Web login enabled for ' + out.username : 'Web login disabled.');
        setTimeout(() => window.location.reload(), 400);
      } catch (err) {
        showToast('Auth error: ' + err.message, 5000);
      }
    }
    """
    return _render_shell("Profile & Goals Setup", "settings", ref_date, body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))


def _build_opp_stock_row(
    r: dict,
    verif_map: dict,
    opp_ips_map: dict[str, dict],
    *,
    is_scan_row: bool = False,
) -> str:
    """Render one Watchlist or Market-Scan candidate row and register its IPS breakdown."""
    sym = r["symbol"]
    qe = r.get("quant_eval") or {}
    score = qe.get("score")
    cov = qe.get("coverage_pct")
    qual = qe.get("quality_score")
    traj = qe.get("trajectory", "N/A")
    val_lbl = qe.get("valuation_label", "Valuation N/A")
    okind = r["opp_kind"]
    badge_kind = "INVEST" if okind == "BUY" else ("HOLD" if okind == "HOLD" else ("SELL" if okind == "AVOID" else "TRIM"))

    cmp_px = float(r.get("cmp") or 0.0)
    tgt_px = float(r.get("target_price") or 0.0)
    mos = r.get("mos_pct")
    mos_str = f" ({mos:+.1f}% vs target)" if mos is not None else ""
    pct_52w = r.get("pct_from_52w_high")
    dip_note = f'<div class="muted">52W High Delta: {pct_52w:+.1f}%</div>' if pct_52w is not None else ""
    px_cell = (
        f"<div><strong>{_inr(cmp_px)}</strong></div>"
        + (f'<div class="muted">Target: {_inr(tgt_px)}{_e(mos_str)}</div>' if tgt_px > 0 else (dip_note or '<div class="muted">No target set</div>'))
    )
    held_cell = (
        f"<div>{_inr(r['held_val'])} ({r['held_qty']} sh)</div><div class='muted'>8% Room: {_inr(r['cap_room'])}</div>"
        if r["held_qty"] > 0 else f"<div>Not held</div><div class='muted'>8% Room: {_inr(r['cap_room'])}</div>"
    )
    pillars = qe.get("pillars") or []
    sym_js = _e(json.dumps(sym))
    pillars_html = "".join(
        f'<button type="button" class="sig-pill" title="Click to explain: {_e(pl)}" onclick="explainOppIps({sym_js}, {_e(json.dumps(str(pl)))})">{_e(pl)} ⓘ</button>'
        for pl in pillars
    )
    q_axis_lbl = "Liquidity Score" if r.get("is_etf") else "Quality"
    q_cls = "sig-pill-good" if (qual is not None and qual >= 65) else ("sig-pill-warn" if (qual is not None and qual < 45) else "")
    t_cls = "sig-pill-good" if "IMPROVING" in str(traj).upper() or "PASSIVE" in str(traj).upper() else ("sig-pill-warn" if "STRUCTURAL" in str(traj).upper() or "INSUFFICIENT" in str(traj).upper() else "")
    v_cls = "sig-pill-good" if any(k in str(val_lbl).upper() for k in ("FAIR", "ATTRACTIVE")) else ("sig-pill-warn" if any(k in str(val_lbl).upper() for k in ("RICH", "PEAK", "NEGEPS")) else "")
    cov_cls = "sig-pill-warn" if (cov is not None and cov < 55) else ""
    axes_html = (
        f'<div class="sig-pills" style="margin-bottom:4px">'
        f'<button type="button" class="sig-pill {q_cls}" title="Explain Axis 1 ({q_axis_lbl})" onclick="explainOppIps({sym_js}, \'QUALITY\')"><strong>{q_axis_lbl}:</strong> {_e(qual if qual is not None else "N/A")}/100 ⓘ</button>'
        f'<button type="button" class="sig-pill {t_cls}" title="Explain Axis 2 (Trajectory)" onclick="explainOppIps({sym_js}, \'TRAJECTORY\')"><strong>Trajectory:</strong> {_e(traj)} ⓘ</button>'
        f'<button type="button" class="sig-pill {v_cls}" title="Explain Axis 3 (Valuation)" onclick="explainOppIps({sym_js}, \'VALUATION\')"><strong>Valuation:</strong> {_e(val_lbl)} ⓘ</button>'
        f'<button type="button" class="sig-pill {cov_cls}" title="Explain Data Coverage Gate" onclick="explainOppIps({sym_js}, \'COVERAGE\')">Cov {_e(cov)}% ⓘ</button>'
        f'</div>'
        f'<div class="sig-pills">{pillars_html}</div>'
        f'<div style="margin-top:4px"><button type="button" class="study-jump" onclick="explainOppIps({sym_js}, \'ALL\')">What these scores mean ⓘ</button></div>'
    )
    opp_ips_map.setdefault(sym, {
        "symbol": sym,
        "company_name": str(r.get("company_name") or sym),
        "is_etf": bool(r.get("is_etf")),
        "opp_call": str(r.get("opp_call") or ""),
        "opp_kind": str(okind or ""),
        "score": score,
        "quality_score": qual,
        "trajectory": str(traj),
        "valuation_label": str(val_lbl),
        "coverage_pct": cov,
        "pillars": [str(pl) for pl in pillars],
        "consistency": str(qe.get("consistency") or ""),
        "cmp": cmp_px,
        "target_price": tgt_px,
        "mos_pct": mos,
        "held_val": float(r.get("held_val") or 0.0),
        "cap_room": float(r.get("cap_room") or 0.0),
        "sig_summary": str(r.get("sig_summary") or ""),
    })
    ai_chip = _render_ai_gist_chip(r.get("ai_verdict"), sym)
    repl_qty = max(1, int(min(25000.0, float(r.get("cap_room") or 25000.0)) // cmp_px)) if (okind == "WATCH" and (score or 0) >= 68 and cmp_px > 0) else 0
    buy_btn = (
        _broker_action_buttons("Zerodha", sym, "BUY", r["buy_qty"], cmp_px, label=f"Kite BUY {r['buy_qty']}")
        if r.get("buy_qty", 0) > 0
        else (
            f'<div class="muted" style="font-size:11px;margin-bottom:4px">Replacement size: ~<strong>{repl_qty} sh</strong> (Rs. 25k via exits)</div>'
            + _broker_action_buttons("Zerodha", sym, "BUY", repl_qty, cmp_px, label=f"Kite Replace {repl_qty}")
            if repl_qty > 0 else ""
        )
    )
    v_obj = verif_map.get(sym)
    opp_sym_html = _render_stock_title(
        sym,
        company_name=r.get("company_name", ""),
        broker_symbol=r.get("broker_symbol", ""),
        isin=r.get("isin", ""),
        subtitle=r.get("thesis") or "-",
    )
    opp_call_lbl = f"{r['opp_call']} ({score}/100)"
    if is_scan_row:
        in_wl = bool(r.get("in_watchlist"))
        act_html = (
            '<span class="badge badge-hold">In Watchlist ✓</span>'
            if in_wl else
            f'<button type="button" class="btn-xs btn-coin" onclick="quickAddWatchlist({sym_js}, {cmp_px:.2f}, {_e(json.dumps(r.get("thesis") or ""))})">+ Add to Watchlist</button>'
        )
        ctrl_html = f'{buy_btn}<div class="action-btns" style="margin-top:6px">{act_html}</div>'
    else:
        ctrl_html = (
            f'{buy_btn}<div class="action-btns" style="margin-top:6px">'
            f'<button type="button" class="btn-xs btn-coin" onclick="verifyWatchlistSym({sym_js}, this)">{"AI Re-check" if v_obj else "Run AI Audit"}</button>'
            f'<button type="button" class="btn-xs btn-copy" onclick="removeWatchlistSym({sym_js})">Remove</button>'
            f'</div>'
        )
    return (
        f'<tr class="{"scan-row" if is_scan_row else "opp-row"}" data-symbol="{_e(sym)}" data-kind="{_e(okind)}">'
        f'<td>{opp_sym_html}</td>'
        f'<td>{px_cell}</td>'
        f'<td>{held_cell}</td>'
        f'<td><button type="button" style="background:none;border:none;padding:0;cursor:pointer" title="Click to explain {_e(opp_call_lbl)}" onclick="explainOppIps({sym_js}, \'ALL\')">{_badge_for_action(badge_kind, opp_call_lbl)}</button></td>'
        f'<td>{axes_html}{ai_chip}</td>'
        f'<td>{ctrl_html}</td>'
        f'</tr>'
    )


def render_opportunities_page(data: dict) -> str:
    """Page 6: Watchlist & NSE Market Scan Screener (Step 1) feeding Tab 7 (Step 2)."""
    opp = data.get("opportunities") or {}
    ref_date = opp.get("ref_date") or data["summary"]["ref_date"]
    items = opp.get("items") or []
    etf_scan = opp.get("etf_market_scan") or []
    stock_scan = opp.get("stock_market_scan") or []
    qual_stocks = opp.get("qualified_buy_stocks") or []
    scan_at = str(opp.get("market_scan_at") or "").strip()
    verif_map = (data.get("stocks") or {}).get("verifications") or {}
    wl_llm_opts = _render_llm_selector_options(data.get("llm"))

    opp_ips_map: dict[str, dict] = {}
    rows_html = [_build_opp_stock_row(r, verif_map, opp_ips_map, is_scan_row=False) for r in items]
    scan_stock_rows_html = [_build_opp_stock_row(r, verif_map, opp_ips_map, is_scan_row=True) for r in stock_scan]

    etf_scan_rows_html: list[str] = []
    etf_pass_cnt = 0
    for e in etf_scan:
        if e.get("gate_ok"):
            etf_pass_cnt += 1
        ltp_e = float(e.get("ltp") or 0.0)
        inav_e = e.get("inav")
        prem_e = e.get("premium_pct")
        trd_e = e.get("turnover_cr")
        chg1y = e.get("chg_365d")
        in_wl_e = bool(e.get("in_watchlist"))
        sym_e = str(e["symbol"])
        sym_e_js = _e(json.dumps(sym_e))
        gate_badge = _badge_for_action("INVEST" if e.get("gate_ok") else "SELL", str(e.get("gate_note") or ""))
        wl_btn_e = (
            '<span class="badge badge-hold">In Watchlist ✓</span>'
            if in_wl_e else
            f'<button type="button" class="btn-xs btn-coin" onclick="quickAddWatchlist({sym_e_js}, 0, {_e(json.dumps(e.get("category") or "NSE ETF Scan"))})">+ Watchlist</button>'
        )
        etf_scan_rows_html.append(
            f'<tr>'
            f'<td><strong>{_e(sym_e)}</strong><div class="muted">{_e(e.get("name", ""))}</div></td>'
            f'<td><span class="badge badge-neutral">{_e(e.get("category", ""))}</span></td>'
            f'<td class="num"><strong>Rs. {ltp_e:,.2f}</strong><div class="muted">{f"iNAV Rs. {float(inav_e):,.2f}" if inav_e else "-"}</div></td>'
            f'<td class="num">{"-" if prem_e is None else f"{prem_e:+.2f}%"}</td>'
            f'<td class="num">{"-" if trd_e is None else f"Rs. {float(trd_e):,.1f} Cr/d"}</td>'
            f'<td class="num">{"-" if chg1y is None else f"{float(chg1y):+.1f}%"}</td>'
            f'<td>{gate_badge}<div style="margin-top:4px">{wl_btn_e}</div></td>'
            f'</tr>'
        )

    cap_note = (
        f'<div class="alert-item alert-warn" style="margin-bottom:14px"><strong>Why New Direct BUYs Are Paused (IPS Stock Cap):</strong> You hold <strong>{opp.get("unique_eq_count", 0)}</strong> unique Direct Equities vs the <strong>15–20</strong> IPS limit. Strong existing core holdings below the 8% cap qualify for <strong>BUY / ACCUMULATE</strong>, liquid passive <strong>ETFs</strong> feed directly into Tab 7, and new single stocks scoring &ge; 68 show as <strong>WATCH (IPS &gt;20 Stock Cap)</strong>.</div>'
        if opp.get("stock_cap_alert") else ""
    )

    redeploy = opp.get("redeploy_plan") or {}
    re_budget = float(redeploy.get("planning_budget") or 0.0)
    qual_names = ", ".join(q["symbol"] for q in qual_stocks[:5]) or "None yet"
    funnel_card = f"""
    <section id="etf-redeploy" class="card" style="border-left:4px solid var(--accent)">
      <div class="card-header" style="margin-bottom:0">
        <div>
          <h2 class="card-title">Step 1 → Step 2 One-Direction Execution Flow (No Double-Counting)</h2>
          <p class="card-sub">This page screens <strong>what qualifies</strong> (ETFs by NSE iNAV &amp; turnover + Stocks by 3-Axis IPS score). Your entire <strong>{_inr(re_budget)}</strong> Stock Exit pool + <strong>Monthly SIPs</strong> are sized cleanly once inside <strong>Tab 7</strong>. Currently feeding Tab 7: <strong>{etf_pass_cnt}</strong> liquid NSE ETFs + <strong>{len(qual_stocks)}</strong> qualified BUY stocks ({_e(qual_names)}).</p>
        </div>
        <a href="/sip-plan#sip-one-time-buy" class="btn btn-primary">Step 2: Execute One-Time &amp; SIP Plan in Tab 7 →</a>
      </div>
    </section>
    """

    body = f"""
    <div class="page-header">
      <div>
        <script id="opp-ips-map" type="application/json">{_json_script_safe(opp_ips_map)}</script>
        <h1 class="page-title">6. Watchlist &amp; Investment Opportunities</h1>
        <p class="page-sub">Step 1 of 2 — Screen Watchlist &amp; live NSE Market Scan candidates (3-Axis IPS, &le; 8% cap, iNAV spread); qualified picks feed straight into Tab 7 execution.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        <label class="muted" style="font-size:12px;display:flex;align-items:center;gap:6px">
          <span>LLM:</span>
          <select id="wl-llm-select" class="input-sm" onchange="localStorage.setItem('pa_llm_choice', this.value)">
            {wl_llm_opts}
          </select>
        </label>
        <a href="/settings#llm-providers" class="btn btn-outline">Configure LLMs ↗</a>
        <button type="button" class="btn btn-dark" onclick="scanMarketOpportunities(this)">Scan Market (ETFs + Nifty 50)</button>
        <button type="button" class="btn btn-primary" onclick="refreshWatchlist(this)">Refresh Watchlist Metrics</button>
        <a href="/sip-plan" class="btn btn-outline">Step 2: SIP &amp; Kids Plan →</a>
      </div>
    </div>

    <section class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Watchlist Symbols</div><div class="kpi-val">{len(items)}</div><div class="kpi-note">Saved in config/watchlist.json</div></div>
      <div class="kpi-card"><div class="kpi-label">Buy / Accumulate Ready</div><div class="kpi-val pos">{opp.get("buy_count", 0)}</div><div class="kpi-note">Feeds Tab 7 Satellite Sleeve ({len(qual_stocks)} total w/ scan)</div></div>
      <div class="kpi-card"><div class="kpi-label">Market Scan ETFs Passed</div><div class="kpi-val pos">{etf_pass_cnt}</div><div class="kpi-note">{len(stock_scan)} Nifty 50 dips scanned{f" ({_e(scan_at)})" if scan_at else ""}</div></div>
      <div class="kpi-card"><div class="kpi-label">Direct Stock Count</div><div class="kpi-val">{opp.get("unique_eq_count", 0)} / 20</div><div class="kpi-note">IPS single-portfolio target: 15–20</div></div>
    </section>

    {cap_note}
    {funnel_card}

    <section class="card">
      <div class="card-header"><h2 class="card-title">Add or Update Watchlist Candidate</h2></div>
      <form onsubmit="return addWatchlistSym(event)" style="display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end">
        <label class="muted">NSE Symbol<br><input id="wl-sym" class="input-sm" placeholder="e.g. HDFCBANK" required></label>
        <label class="muted">Target Buy Price (Rs., 0 = CMP)<br><input id="wl-target" type="number" step="0.05" class="input-sm" value="0"></label>
        <label class="muted" style="flex:1;min-width:220px">Investment Thesis / Trigger<br><input id="wl-thesis" class="input-sm" style="width:100%" placeholder="Quality moat, ROE > 15%, buy on dip..."></label>
        <button type="submit" class="btn btn-dark">+ Add / Update Watchlist</button>
      </form>
    </section>

    <section id="scored-opportunities" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Scored Opportunities (Your Watchlist)</h2>
          <p class="card-sub">Click any score pill, pillar badge, or <strong>What these scores mean ⓘ</strong> below to open a detailed popup explaining Quality, Trajectory, Valuation, and Coverage weights.</p>
        </div>
        <button type="button" class="btn btn-outline" onclick="explainOppIps('__LEGEND__', 'LEGEND')">How 3-Axis IPS Scoring Works ⓘ</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol &amp; Thesis</th><th>Price &amp; Target</th><th>Held &amp; 8% Cap</th><th>Opportunity Call</th><th><button type="button" class="th-jump" onclick="explainOppIps('__LEGEND__', 'LEGEND')">3-Axis IPS Breakdown ⓘ</button></th><th>Actions</th></tr></thead>
          <tbody>{''.join(rows_html) or '<tr><td colspan="6" class="muted">Watchlist is empty. Add a symbol above.</td></tr>'}</tbody>
        </table>
      </div>
    </section>

    <section id="market-scan" class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">Market Scan: Live NSE ETF iNAV Gate &amp; Nifty 50 Quality Dips</h2>
          <p class="card-sub">Feeds qualified ETFs and dip stocks into Tab 7 without needing manual tracking{f" · Last Nifty 50 scan: <strong>{_e(scan_at)}</strong>" if scan_at else " · Click <strong>Scan Market (ETFs + Nifty 50)</strong> above to populate Nifty 50 dips"}.</p>
        </div>
      </div>
      <h3 style="margin:4px 0 8px;font-size:14.5px">NSE ETF Liquidity &amp; iNAV Scan ({len(etf_scan)} ETFs)</h3>
      <div class="table-wrap" style="margin-bottom:16px">
        <table>
          <thead><tr><th>NSE ETF &amp; Underlying</th><th>Category</th><th class="num">LTP &amp; iNAV</th><th class="num">Prem / Disc</th><th class="num">NSE Turnover</th><th class="num">1Y Return</th><th>Tab 7 Gate &amp; Watchlist</th></tr></thead>
          <tbody>{''.join(etf_scan_rows_html) or '<tr><td colspan="7" class="muted">No cached NSE ETFs yet. Click Scan Market above.</td></tr>'}</tbody>
        </table>
      </div>
      <h3 style="margin:0 0 8px;font-size:14.5px">Nifty 50 Quality Dip Scan ({len(stock_scan)} Candidates · Steepest 52W Discounts)</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Symbol &amp; Dip</th><th>Price &amp; 52W Delta</th><th>Held &amp; 8% Cap</th><th>Opportunity Call</th><th>3-Axis IPS Breakdown</th><th>Watchlist / Order</th></tr></thead>
          <tbody>{''.join(scan_stock_rows_html) or '<tr><td colspan="6" class="muted">No Nifty 50 market scan cached yet. Click Scan Market (ETFs + Nifty 50) above to pull top index dips and score them.</td></tr>'}</tbody>
        </table>
      </div>
    </section>
    """

    extra_js = r"""
    function _describeOppPillar(tok) {
      const t = String(tok || '').trim();
      const u = t.toUpperCase();
      if (u.startsWith('ROCE ')) {
        return {
          title: t + ' · Axis 1: Capital Efficiency (0–25 pts)',
          meaning: 'Return on Capital Employed (Screener). Scoring: >=15% earns full 25/25 (Coffee Can moat), 12–14.9% earns 16/25, 8–11.9% earns 8/25, <8% earns 0/25.',
        };
      }
      if (u.startsWith('ROE ')) {
        return {
          title: t + ' · Axis 1: Bank/NBFC Capital Efficiency (0–25 pts)',
          meaning: 'Banks & NBFCs are exempt from ROCE/D/E and scored on Return on Equity: >=13% earns 25/25, 10–12.9% earns 16/25, <10% earns 0–8/25.',
        };
      }
      if (u.includes('PROFIT') || u.includes('NEGEPS') || u.includes('POSITIVE EPS')) {
        return {
          title: t + ' · Axis 1: Earnings & Profitability (0–25 pts)',
          meaning: 'TTM or 5Y profit growth >=12–15% earns full 25/25; positive EPS with slower growth earns 15/25; negative TTM profit / NegEPS earns 0/25.',
        };
      }
      if (u.includes('SALES') || u.includes('FCF') || u.includes('FIN SECTOR')) {
        return {
          title: t + ' · Axis 1: Revenue Growth & Cash Flow (0–20 pts)',
          meaning: 'Sales CAGR >=12% earns 10/10 (5–11.9% earns 6/10, <5% earns 0/10). Positive FCF earns 10/10 (negative FCF but <2 negative CFO years in 5Y earns 4/10; persistent cash burn earns 0/10).',
        };
      }
      if (u.includes('INST') || u.includes('200DMA')) {
        return {
          title: t + ' · Axis 2: Institutional Flows & 200-DMA Trend (0–15 pts)',
          meaning: 'Smart money (FII+DII QoQ >= +0.2pp earns 8/8; flat earns 4/8; heavy outflow <= -0.5pp earns 0/8) + Trend vs 200-DMA (>=0% earns 7/7; within -10% earns 3/7; deeper downtrend earns 0/7).',
        };
      }
      if (u.includes('P/E') || u.includes('P/B') || u.includes('INAV')) {
        return {
          title: t + ' · Axis 3: Valuation Gate (0–15 pts)',
          meaning: 'Non-financials: P/E <= 1.25x Sector P/E earns 15/15; moderate P/E earns 10/15; Peak P/E >65 near 52W high scores 2/15 (trim risk). Banks/NBFCs: P/B <=1.8x (15), <=3.0x (11), <=4.5x (6), >4.5x (2). ETFs: iNAV premium <=0.75% earns +20pts; >2% penalized -30pts.',
        };
      }
      if (u.startsWith('TURNOVER') || u.startsWith('PREM') || u.startsWith('1Y ')) {
        return {
          title: t + ' · ETF Liquidity & Execution Metric',
          meaning: 'Checks NSE daily turnover (>=Rs. 10Cr/day +25pts, >=2Cr +15pts for tight fills) and price premium/discount vs live iNAV (always use Limit orders near iNAV).',
        };
      }
      if (u.startsWith('GNPA') || u.startsWith('NNPA') || u.startsWith('NIM') || u.startsWith('CASA') || u.startsWith('ORDER BOOK') || u.startsWith('RISK/KPI')) {
        return {
          title: t + ' · Sector KPI / AI Risk Adjustment',
          meaning: 'Live banking/order-book KPI or AI deterioration penalty applied on top of the base 100-pt financial score (e.g. GNPA <=2% adds +4; GNPA >5% subtracts -6).',
        };
      }
      return {
        title: t,
        meaning: 'Pillar contributing to the composite 0–100 IPS score (total earned / available weight × 100).',
      };
    }

    function explainOppIps(symbol, focusAxis) {
      const modal = document.getElementById('sig-modal');
      const titleEl = document.getElementById('sig-modal-title');
      const bodyEl = document.getElementById('sig-modal-body');
      if (!modal || !titleEl || !bodyEl) return;

      let map = {};
      try {
        map = JSON.parse(document.getElementById('opp-ips-map')?.textContent || '{}');
      } catch (e) { map = {}; }

      if (symbol === '__LEGEND__' || !map[symbol]) {
        titleEl.textContent = '3-Axis IPS Scoring Guide (0–100 Scale)';
        bodyEl.innerHTML =
          `<div class="sig-explain-box focused"><strong>Composite Score = (Earned Points / Available Weight) &times; 100 &plusmn; Risk/KPI Adj</strong>` +
          `<div style="font-size:12.5px;color:#334155;margin-top:5px"><strong>Decision Thresholds:</strong> <strong>&ge; 68</strong> = BUY / ACCUMULATE ready (if within Target Price, 8% Net-Worth Cap, and 15–20 Stock Cap) · <strong>50–67</strong> = WATCH / Wait for dip · <strong>&lt; 50</strong> = AVOID · <strong>&lt; 55% Coverage</strong> = VERIFY missing data first.</div></div>` +
          `<div class="sig-explain-box"><strong>Axis 1 — Quality (70 pts for Stocks / Liquidity Score for ETFs)</strong><div style="font-size:12.5px;color:#334155;margin-top:4px">Measures business durability: Capital Efficiency ROCE/ROE (25 pts) + Earnings Growth (25 pts) + 5Y Sales &amp; Free Cash Flow (20 pts). Strong compounders score &ge; 65/100 here.</div></div>` +
          `<div class="sig-explain-box"><strong>Axis 2 — Trajectory (15 pts + Qualitative Direction)</strong><div style="font-size:12.5px;color:#334155;margin-top:4px"><strong>IMPROVING / STABLE</strong> (trend &amp; earnings intact) vs <strong>CYCLICAL WEAKNESS</strong> (below 200-DMA but Quality &ge; 55) vs <strong>STRUCTURAL DETERIORATION</strong> (negative EPS/sales contraction) vs <strong>INSUFFICIENT DATA</strong> (&lt;55% coverage).</div></div>` +
          `<div class="sig-explain-box"><strong>Axis 3 — Valuation &amp; Margin of Safety (15 pts)</strong><div style="font-size:12.5px;color:#334155;margin-top:4px">Checks Sector P/E (Fair &le; 1.25x sector = 15/15; Peak P/E &gt; 65 = 2/15) or P/B for Banks/NBFCs (&le; 1.8x = 15/15), plus your Target Buy Price &amp; MOS %.</div></div>` +
          `<div class="sig-explain-box"><strong>Data Coverage Gate (Cov %)</strong><div style="font-size:12.5px;color:#334155;margin-top:4px">Shows % of the 100 weight points populated from Screener + NSE + Yahoo. Below <strong>55%</strong> blocks blind BUY/SELL calls until metrics are refreshed or verified.</div></div>`;
        modal.classList.add('open');
        return;
      }

      const d = map[symbol];
      const fU = String(focusAxis || 'ALL').toUpperCase();
      titleEl.textContent = `${d.symbol} (${d.company_name}) · 3-Axis IPS Breakdown`;

      const scoreTxt = d.score !== null && d.score !== undefined ? `${d.score}/100` : 'N/A';
      const qualTxt = d.quality_score !== null && d.quality_score !== undefined ? `${d.quality_score}/100` : 'N/A';
      const mosNote = d.target_price > 0
        ? `Target Rs. ${Number(d.target_price).toLocaleString('en-IN')} (${d.mos_pct !== null && d.mos_pct !== undefined ? (d.mos_pct >= 0 ? '+' : '') + d.mos_pct + '% margin of safety' : 'MOS N/A'})`
        : 'No custom target set (using CMP + valuation gate)';

      const axisCards = [
        {
          key: 'SUMMARY',
          title: `Composite Score: ${scoreTxt} → ${d.opp_call}`,
          badge: d.opp_kind || 'SCORE',
          focused: fU === 'ALL',
          text: (d.is_etf
            ? 'ETFs start at 50 pts and add up to +25 for NSE daily turnover (>=Rs. 10Cr/day) and +20 for tight iNAV spread (<=0.75%); >2% premium subtracts 30 pts.'
            : 'Scores >= 68 qualify as BUY/ACCUMULATE (subject to Target Price, 8% cap, and 15–20 stock cap). Scores 50–67 wait on Watchlist; < 50 mark AVOID.')
            + (d.consistency ? ' Summary: ' + d.consistency : ''),
        },
        {
          key: 'QUALITY',
          title: d.is_etf ? `Axis 1 · Liquidity & Spread Score: ${qualTxt}` : `Axis 1 · Business Quality: ${qualTxt} (70% Weight)`,
          badge: qualTxt,
          focused: fU === 'QUALITY',
          text: d.is_etf
            ? 'Evaluates NSE turnover depth and iNAV tracking tightness so you do not lose money to wide bid-ask spreads.'
            : 'Normalized score across ROCE/ROE (25 pts), Profit Growth/EPS (25 pts), and Sales + Free Cash Flow (20 pts). Quality >= 65/100 protects against selling great businesses in temporary dips.',
        },
        {
          key: 'TRAJECTORY',
          title: `Axis 2 · Trajectory: ${d.trajectory} (15% Weight)`,
          badge: d.trajectory,
          focused: fU === 'TRAJECTORY',
          text: 'Combines FII+DII QoQ accumulation (0–8 pts), 200-DMA price trend (0–7 pts), and earnings direction. IMPROVING/STABLE supports accumulation; CYCLICAL WEAKNESS means wait near 200-DMA; STRUCTURAL DETERIORATION signals an earnings trap.',
        },
        {
          key: 'VALUATION',
          title: `Axis 3 · Valuation: ${d.valuation_label} (15% Weight)`,
          badge: d.valuation_label,
          focused: fU === 'VALUATION',
          text: `Checks Peer P/E vs Sector (<=1.25x earns full 15/15; Peak P/E >65 cuts to 2/15) or P/B for Financials. Your entry check: ${mosNote}.`,
        },
        {
          key: 'COVERAGE',
          title: `Data Coverage Gate: ${d.coverage_pct}%`,
          badge: d.coverage_pct >= 55 ? 'PASS (>=55%)' : 'LOW (<55%)',
          focused: fU === 'COVERAGE',
          text: 'Percentage of the 100-point IPS model backed by live Screener/NSE/Yahoo fields. Below 55% prevents false automated BUY/SELL calls — click Refresh Watchlist Metrics or Run AI Audit to fill gaps.',
        },
      ];

      const pillarBoxes = (d.pillars || []).map(pl => {
        const info = _describeOppPillar(pl);
        const isFoc = String(focusAxis || '') === String(pl);
        return `<div class="sig-explain-box ${isFoc ? 'focused' : ''}">` +
          `<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><strong>${_escHtml(info.title)}</strong><span class="badge ${isFoc ? 'badge-invest' : 'badge-neutral'}">Pillar Detail</span></div>` +
          `<div style="font-size:12.5px;color:#334155;margin-top:4px">${_escHtml(info.meaning)}</div>` +
          `</div>`;
      }).join('');

      bodyEl.innerHTML =
        axisCards.map(c =>
          `<div class="sig-explain-box ${c.focused ? 'focused' : ''}">` +
          `<div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><strong>${_escHtml(c.title)}</strong><span class="badge ${c.focused ? 'badge-invest' : 'badge-neutral'}">${_escHtml(c.badge)}</span></div>` +
          `<div style="font-size:12.5px;color:#334155;margin-top:4px">${_escHtml(c.text)}</div>` +
          `</div>`
        ).join('') +
        (pillarBoxes ? `<div class="muted" style="margin-top:4px;font-weight:700">Exact Point-by-Point Pillars for ${_escHtml(d.symbol)}</div>` + pillarBoxes : '');

      modal.classList.add('open');
    }

    async function addWatchlistSym(ev) {
      ev.preventDefault();
      const symbol = (document.getElementById('wl-sym')?.value || '').trim().toUpperCase();
      const target_price = parseFloat(document.getElementById('wl-target')?.value || '0');
      const thesis = (document.getElementById('wl-thesis')?.value || '').trim();
      if (!symbol) return false;
      try {
        const res = await fetch('/api/watchlist', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'add', symbol, target_price, thesis }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed to add');
        showToast('Saved ' + symbol + ' to watchlist. Refreshing...');
        setTimeout(() => window.location.reload(), 400);
      } catch (err) {
        showToast('Watchlist error: ' + err.message, 5000);
      }
      return false;
    }

    async function removeWatchlistSym(symbol) {
      try {
        const res = await fetch('/api/watchlist', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'remove', symbol }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed');
        window.location.reload();
      } catch (err) {
        showToast('Remove error: ' + err.message, 5000);
      }
    }

    async function refreshWatchlist(btn) {
      if (window.__wlRefreshBusy) return;
      window.__wlRefreshBusy = true;
      if (btn) { btn.disabled = true; btn.textContent = 'Starting refresh...'; }
      try {
        const res = await fetch('/api/watchlist/refresh?async=1', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Refresh failed');
        if (out.status === 'running' && out.job_id) {
          await _pollRefreshJob(out.job_id, btn, 'Refresh Watchlist Metrics', (r) => {
            showToast('Refreshed ' + (r.refreshed || 0) + '/' + (r.total || 0) + ' watchlist symbols.');
          });
        } else {
          showToast('Refreshed ' + (out.refreshed || 0) + '/' + (out.total || 0) + ' watchlist symbols.');
        }
        setTimeout(() => window.location.reload(), 400);
      } catch (err) {
        showToast('Refresh error: ' + err.message, 5000);
        window.__wlRefreshBusy = false;
        if (btn) { btn.disabled = false; btn.textContent = 'Refresh Watchlist Metrics'; }
      }
    }

    async function verifyWatchlistSym(symbol, btn) {
      const llmSel = document.getElementById('wl-llm-select');
      const rawChoice = llmSel ? String(llmSel.value || '') : '';
      const parts = rawChoice.split('::');
      const provider = parts[0] || '';
      const model = parts.slice(1).join('::') || '';
      if (btn) { btn.disabled = true; btn.textContent = 'Running...'; }
      try {
        const res = await fetch('/api/verify-exit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ symbol, force: true, provider: provider || null, model: model || null }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'AI Audit failed');
        showToast('Completed AI check for ' + symbol);
        setTimeout(() => window.location.reload(), 500);
      } catch (err) {
        showToast('AI error: ' + err.message, 5000);
        if (btn) { btn.disabled = false; btn.textContent = 'Run AI Audit'; }
      }
    }

    async function scanMarketOpportunities(btn) {
      if (window.__mktScanBusy) return;
      window.__mktScanBusy = true;
      if (btn) { btn.disabled = true; btn.textContent = 'Scanning NSE Market...'; }
      try {
        const res = await fetch('/api/watchlist/scan?async=1', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Market scan failed');
        if (out.status === 'running' && out.job_id) {
          await _pollRefreshJob(out.job_id, btn, 'Scan Market (ETFs + Nifty 50)', (r) => {
            showToast('Scanned ' + (r.etf_count || 0) + ' NSE ETFs & ' + (r.stocks_scanned || 0) + ' Nifty 50 dips.');
          });
        } else {
          showToast('Scanned ' + (out.etf_count || 0) + ' NSE ETFs & ' + (out.stocks_scanned || 0) + ' Nifty 50 dips.');
        }
        setTimeout(() => window.location.reload(), 400);
      } catch (err) {
        showToast('Market scan error: ' + err.message, 5000);
        window.__mktScanBusy = false;
        if (btn) { btn.disabled = false; btn.textContent = 'Scan Market (ETFs + Nifty 50)'; }
      }
    }

    async function quickAddWatchlist(symbol, targetPrice, thesis) {
      try {
        const res = await fetch('/api/watchlist', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'add', symbol, target_price: Number(targetPrice || 0), thesis: String(thesis || '') }),
        });
        const out = await res.json();
        if (!res.ok || !out.ok) throw new Error(out.error || 'Failed to add');
        showToast('Added ' + symbol + ' to Watchlist (now feeds Tab 7).');
        setTimeout(() => window.location.reload(), 350);
      } catch (err) {
        showToast('Add error: ' + err.message, 5000);
      }
    }
    """
    return _render_shell("Opportunities", "opportunities", ref_date, body, extra_js=extra_js, auth_enabled=bool((data.get("auth") or {}).get("enabled")))
