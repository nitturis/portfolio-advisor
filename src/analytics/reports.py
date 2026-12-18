from datetime import date
import math
import os
import shutil

import pandas as pd

from src.analytics.ai_verifier import (
    enrich_verifications_with_freshness,
    evaluate_pre_exit_quantitatively,
    extract_ai_verdict_gist,
)
from src.analytics.engine import (
    _allocate_goal_sips,
    _build_fd_maturity_alerts,
    _build_fy_start_alerts,
    _build_idle_liquidity_alerts,
    _build_rebalance_window_alerts,
    _upcoming_purchases,
    analyze_fd_vs_mf,
    compute_age,
)
from src.ingest.fundamentals import assess_stock_signal
from src.ingest.market_data import is_mutual_fund_row
from src.ingest.mf_analytics import classify_mf_passive_profile

DEFAULT_TAX_BUCKETS = {
    "ICICI Direct": "Self (Primary PAN)",
    "Zerodha": "Self (Primary PAN)",
}


def get_tax_bucket(broker: str, profile: dict) -> str:
    buckets = profile.get("broker_tax_buckets") or DEFAULT_TAX_BUCKETS
    if broker in buckets:
        return buckets[broker]
    if str(broker).startswith("Zerodha") and "Zerodha" in buckets:
        return buckets["Zerodha"]
    return buckets.get(broker, "Self (Primary PAN)")


def is_spouse_bucket(broker: str, profile: dict) -> bool:
    bucket = get_tax_bucket(broker, profile).lower()
    return "spouse" in bucket or "wife" in bucket


def short_bucket_label(broker: str, profile: dict) -> str:
    owner = "Spouse" if is_spouse_bucket(broker, profile) else "Self"
    short_brk = "ICICI" if "icici" in broker.lower() else broker
    return f"{owner} ({short_brk})"


def _format_tax_buckets_banner(brokers: list[str], profile: dict) -> str:
    if not brokers:
        buckets = profile.get("broker_tax_buckets") or DEFAULT_TAX_BUCKETS
        pairs = [f"`{k}` = **{v}**" for k, v in buckets.items()]
    else:
        pairs = [f"`{b}` = **{get_tax_bucket(b, profile)}**" for b in sorted(set(brokers))]
    return "> **Tax Buckets:** " + " | ".join(pairs)


def _md_cell(text: object) -> str:
    """Escape pipes and newlines so values never break Markdown table columns."""
    return str(text).replace("|", " · ").replace("\n", " ").strip()


def plan_cross_account_exits(
    holdings: pd.DataFrame,
    fundamentals: dict[str, dict] | None,
    profile: dict,
) -> list[dict]:
    """Build share-level exit/trim plans for stocks held across multiple broker accounts."""
    if holdings.empty:
        return []

    eq = holdings[holdings["asset_class"] == "Direct Equity"]
    if eq.empty:
        return []

    fund_map = fundamentals or {}
    plans: list[dict] = []

    for sym, grp in eq.groupby("symbol"):
        brokers = sorted(grp["broker"].unique())
        if len(brokers) < 2:
            continue

        by_broker = {}
        for _, r in grp.iterrows():
            by_broker[r["broker"]] = {
                "broker": str(r["broker"]),
                "is_spouse": is_spouse_bucket(str(r["broker"]), profile),
                "qty": float(r["qty"]),
                "avg": float(r["avg_price"]),
                "ltp": float(r["current_price"]),
                "val": float(r["current_value"]),
                "pnl": float(r["unrealized_pnl"]),
            }

        self_legs = [v for v in by_broker.values() if not v["is_spouse"]]
        spouse_legs = [v for v in by_broker.values() if v["is_spouse"]]
        self_leg = self_legs[0] if self_legs else None
        spouse_leg = spouse_legs[0] if spouse_legs else None

        tot_val = grp["current_value"].sum()
        tot_pnl = grp["unrealized_pnl"].sum()
        sig = assess_stock_signal(fund_map.get(sym), is_loss=(tot_pnl < 0), is_micro=(tot_val < 25000))
        score = sig["score"]

        action = "HOLD BOTH"
        sell_broker = "-"
        sell_broker_raw = "-"
        sell_qty = 0
        part_qty = 0
        rationale = "Strong fundamentals across separate accounts."

        if self_leg and spouse_leg:
            s_brk = self_leg["broker"]
            w_brk = spouse_leg["broker"]
            s_qty = int(round(self_leg["qty"]))
            w_qty = int(round(spouse_leg["qty"]))
            s_val, s_pnl = self_leg["val"], self_leg["pnl"]
            w_val, w_pnl = spouse_leg["val"], spouse_leg["pnl"]

            if score is not None and score <= 1:
                if w_pnl < 0 <= s_pnl:
                    action = "EXIT SPOUSE LOSS LEG"
                    sell_broker_raw = w_brk
                    sell_broker = f"{w_brk} (Spouse)"
                    sell_qty = w_qty
                    part_qty = math.ceil(w_qty / 2)
                    rationale = (
                        f"Sell {w_qty} in {w_brk} to harvest Rs. {w_pnl:,.0f} loss in Spouse PAN "
                        f"(or {part_qty} for 50% trim)."
                    )
                elif s_pnl < 0:
                    action = "EXIT SELF LOSS LEG"
                    sell_broker_raw = s_brk
                    sell_broker = f"{s_brk} (Self)"
                    sell_qty = s_qty
                    part_qty = math.ceil(s_qty / 2)
                    rationale = (
                        f"Sell {s_qty} in {s_brk} to harvest Rs. {s_pnl:,.0f} loss in Self PAN "
                        f"(or {part_qty} for 50% trim)."
                    )
                else:
                    action = "PART-EXIT 50% SELF"
                    sell_broker_raw = s_brk
                    sell_broker = f"{s_brk} (Self)"
                    sell_qty = math.ceil(s_qty / 2)
                    part_qty = sell_qty
                    rationale = f"Trim {sell_qty}/{s_qty} in {s_brk} (Self) to reduce neutral/weak exposure."
            elif s_val < 25000 and w_val < 25000 and s_pnl < 0 and w_pnl < 0:
                action = "CONSOLIDATE / HARVEST SELF"
                sell_broker_raw = s_brk
                sell_broker = f"{s_brk} (Self)"
                sell_qty = s_qty
                part_qty = math.ceil(s_qty / 2)
                rationale = (
                    f"Both < Rs. 25k & in loss; sell {s_qty} in {s_brk} (Rs. {s_pnl:,.0f} Self loss), "
                    f"keep {w_qty} in {w_brk}."
                )
            elif (
                s_val < 25000
                or abs(s_pnl) < 500
                or (w_val > 0 and s_val <= 0.35 * w_val)
            ):
                action = "EXIT SELF STUB (OPTIONAL)"
                sell_broker_raw = s_brk
                sell_broker = f"{s_brk} (Self)"
                sell_qty = s_qty
                part_qty = math.ceil(s_qty / 2)
                rationale = (
                    f"Keep low-cost {w_brk} ({w_qty} sh, Rs. {w_pnl:+,.0f}). "
                    f"Sell {s_qty} {s_brk} stub (tax P&L Rs. {s_pnl:+,.0f}) if trimming equity."
                )
            else:
                action = "HOLD BOTH"
                sell_broker_raw = s_brk
                sell_broker = f"{s_brk} (Self)"
                sell_qty = 0
                part_qty = math.ceil(s_qty / 2)
                rationale = (
                    f"Meaningful size in both PANs; hold both "
                    f"(or sell {part_qty}/{s_qty} in {s_brk} if trimming)."
                )
        elif len(self_legs) >= 2 or len(spouse_legs) >= 2:
            # Same-PAN multi-broker duplicate: consolidate smaller leg into larger core
            legs_sorted = sorted(by_broker.values(), key=lambda x: x["val"])
            small_leg = legs_sorted[0]
            large_leg = legs_sorted[-1]
            sm_qty = int(round(small_leg["qty"]))
            action = "CONSOLIDATE SAME-PAN STUB"
            sell_broker_raw = small_leg["broker"]
            sell_broker = short_bucket_label(small_leg["broker"], profile)
            sell_qty = sm_qty
            part_qty = math.ceil(sm_qty / 2)
            self_leg = small_leg
            spouse_leg = large_leg
            rationale = (
                f"Same-PAN overlap: consolidate smaller {small_leg['broker']} lot ({sm_qty} sh) "
                f"with {large_leg['broker']} ({int(round(large_leg['qty']))} sh)."
            )

        plans.append({
            "symbol": sym,
            "self_leg": self_leg,
            "spouse_leg": spouse_leg,
            "tot_val": tot_val,
            "tot_pnl": tot_pnl,
            "signal": sig,
            "action": action,
            "sell_broker": sell_broker,
            "sell_broker_raw": sell_broker_raw,
            "sell_qty": sell_qty,
            "part_qty": part_qty,
            "rationale": rationale,
        })

    return plans


def plan_mf_switches(
    holdings: pd.DataFrame,
    profile: dict,
    ledger_stats: dict | None = None,
) -> dict:
    """Calculate exact Regular-to-Direct MF switch units within Self PAN LTCG budget."""
    inv = profile.get("investor", {})
    annual_limit = float(inv.get("annual_ltcg_exempt_limit", 125000))
    manual_realized = max(0.0, float(inv.get("realized_ltcg_fy", 0)))
    lsum = (ledger_stats or {}).get("summary", {}) if (ledger_stats or {}).get("available") else {}
    ledger_fy_ltcg = float(lsum.get("fy_realized_ltcg", 0.0)) if lsum else 0.0
    ledger_fy_stcg = float(lsum.get("fy_realized_stcg", 0.0)) if lsum else 0.0
    already_realized = max(manual_realized, ledger_fy_ltcg)
    ltcg_limit = max(0.0, annual_limit - already_realized)

    if holdings.empty:
        return {
            "loss_exits": [],
            "equity_switches": [],
            "debt_regular": [],
            "direct_mfs": [],
            "ltcg_limit": ltcg_limit,
            "ltcg_used": 0.0,
            "loss_offset_created": 0.0,
            "deferred_equity_val": 0.0,
            "ledger_fy_ltcg": ledger_fy_ltcg,
            "ledger_fy_stcg": ledger_fy_stcg,
            "fy_label": (ledger_stats or {}).get("fy_label", ""),
        }

    mf_mask = holdings.apply(is_mutual_fund_row, axis=1)
    mfs = holdings[mf_mask].copy()
    reg = mfs[mfs["plan_type"] == "Regular"].copy()
    direct = mfs[mfs["plan_type"] == "Direct"].copy()

    loss_exits = []
    debt_regular = []
    equity_gain_candidates = []
    loss_offset_created = 0.0

    for _, r in reg.iterrows():
        qty = float(r["qty"])
        nav = float(r["current_price"])
        avg = float(r["avg_price"])
        val = float(r["current_value"])
        pnl = float(r["unrealized_pnl"])
        asset_cls = str(r["asset_class"])

        pp = classify_mf_passive_profile(str(r["name"]), plan_type="Regular", asset_class=asset_cls)
        invested_val = float(r.get("invested_value") or max(0.0, val - pnl))
        brk_s = str(r.get("broker") or "ICICI Direct")
        entry = {
            "name": r["name"],
            "broker": brk_s,
            "b_short": short_bucket_label(brk_s, profile),
            "asset_class": asset_cls,
            "units": qty,
            "avg_nav": avg,
            "cur_nav": nav,
            "invested": invested_val,
            "value": val,
            "pnl": pnl,
            "annual_trail_fee": val * 0.009,
            "strategy_layer": pp["strategy_layer"],
            "is_passive": pp["is_passive"],
            "switch_target": pp["switch_target"],
        }

        if pnl < 0:
            entry["switch_units"] = qty
            entry["switch_value"] = val
            entry["est_gain"] = pnl
            loss_exits.append(entry)
            loss_offset_created += abs(pnl)
        elif asset_cls == "Debt MF":
            debt_regular.append(entry)
        else:
            gain_ratio = (pnl / val) if val > 0 else 1.0
            entry["gain_per_unit"] = max(0.0, nav - avg)
            entry["gain_ratio"] = gain_ratio
            equity_gain_candidates.append(entry)

    equity_gain_candidates.sort(key=lambda x: x["gain_ratio"])

    remaining_ltcg = ltcg_limit
    ltcg_used = 0.0
    deferred_equity_val = 0.0
    equity_switches = []

    for item in equity_gain_candidates:
        pnl = item["pnl"]
        val = item["value"]
        units = item["units"]
        nav = item["cur_nav"]
        gpu = item["gain_per_unit"]

        if remaining_ltcg <= 1.0:
            switch_units = 0.0
            switch_val = 0.0
            est_gain = 0.0
            status = "DEFER TO NEXT FY"
        elif pnl <= remaining_ltcg:
            switch_units = units
            switch_val = val
            est_gain = pnl
            remaining_ltcg -= pnl
            ltcg_used += pnl
            status = "FULL SWITCH NOW"
        elif gpu > 0 and nav > 0:
            switch_units = round(min(units, remaining_ltcg / gpu), 3)
            switch_val = switch_units * nav
            est_gain = switch_units * gpu
            ltcg_used += est_gain
            remaining_ltcg = max(0.0, remaining_ltcg - est_gain)
            status = "PART SWITCH NOW"
        else:
            switch_units = 0.0
            switch_val = 0.0
            est_gain = 0.0
            status = "DEFER TO NEXT FY"

        rem_val = max(0.0, val - switch_val)
        deferred_equity_val += rem_val

        equity_switches.append({
            **item,
            "switch_units": switch_units,
            "switch_value": switch_val,
            "est_gain": est_gain,
            "remaining_value": rem_val,
            "status": status,
        })

    direct_list = []
    for _, r in direct.iterrows():
        val_d = float(r["current_value"])
        pnl_d = float(r["unrealized_pnl"])
        inv_d = float(r.get("invested_value") or max(0.0, val_d - pnl_d))
        brk_d = str(r.get("broker") or "Zerodha")
        direct_list.append({
            "name": r["name"],
            "broker": brk_d,
            "b_short": short_bucket_label(brk_d, profile),
            "asset_class": r["asset_class"],
            "units": float(r["qty"]),
            "avg_nav": float(r["avg_price"]),
            "cur_nav": float(r["current_price"]),
            "invested": inv_d,
            "value": val_d,
            "pnl": pnl_d,
        })

    return {
        "loss_exits": loss_exits,
        "equity_switches": equity_switches,
        "debt_regular": debt_regular,
        "direct_mfs": direct_list,
        "ltcg_limit": ltcg_limit,
        "ltcg_used": ltcg_used,
        "loss_offset_created": loss_offset_created,
        "deferred_equity_val": deferred_equity_val,
        "ledger_fy_ltcg": ledger_fy_ltcg,
        "ledger_fy_stcg": ledger_fy_stcg,
        "fy_label": (ledger_stats or {}).get("fy_label", ""),
    }


def _classify_micro_stocks(
    grouped: pd.DataFrame, fund_map: dict[str, dict], profile: dict
) -> tuple[list[dict], list[dict]]:
    """Classify < Rs. 25k Direct Equity positions with exact sell/part-exit share counts."""
    micro = grouped[(grouped["asset"] == "Direct Equity") & (grouped["val"] < 25000)]
    loss_rows: list[dict] = []
    gain_rows: list[dict] = []

    for _, r in micro.iterrows():
        sym = r["symbol"]
        qty = int(round(float(r["qty"])))
        val = float(r["val"])
        pnl = float(r["pnl"])
        invested = float(r.get("invested") or max(0.0, val - pnl))
        avg_price = (invested / qty) if qty > 0 and invested > 0 else float(r["ltp"])
        pnl_pct = (pnl / invested * 100.0) if invested > 0 else 0.0
        broker = r["broker"]
        is_loss = pnl < 0
        fund = fund_map.get(sym)
        sig = assess_stock_signal(fund, is_loss=is_loss, is_micro=True)
        verdict = sig["verdict"]
        score = int(sig["score"]) if sig.get("score") is not None else 0
        dma200 = (fund or {}).get("pct_vs_200dma")
        dd52 = (fund or {}).get("pct_from_52w_high")
        inst_qoq = (
            float((fund or {}).get("fii_qoq_pp") or 0.0)
            + float((fund or {}).get("dii_qoq_pp") or 0.0)
        )

        if is_loss:
            if "HARVEST / EXIT" in verdict or "TAX-LOSS HARVEST" in verdict:
                sell_qty = qty
            elif "REVIEW / TRIM" in verdict:
                sell_qty = math.ceil(qty / 2)
            else:
                sell_qty = 0
            loss_rows.append({
                "symbol": sym,
                "broker": broker,
                "bucket": get_tax_bucket(broker, profile),
                "qty": qty,
                "sell_qty": sell_qty,
                "avg_price": round(avg_price, 2),
                "invested": round(invested, 0),
                "ltp": float(r["ltp"]),
                "val": val,
                "pnl": pnl,
                "pnl_pct": round(pnl_pct, 1),
                "est_loss_booked": pnl * (sell_qty / qty) if qty > 0 else 0.0,
                "verdict": verdict,
                "summary": sig["summary"],
                "score": score,
                "pct_vs_200dma": dma200,
                "pct_from_52w_high": dd52,
                "inst_qoq": inst_qoq,
            })
        else:
            sell_qty = qty if "PRUNE / EXIT" in verdict else 0
            gain_rows.append({
                "symbol": sym,
                "broker": broker,
                "bucket": get_tax_bucket(broker, profile),
                "qty": qty,
                "sell_qty": sell_qty,
                "avg_price": round(avg_price, 2),
                "invested": round(invested, 0),
                "ltp": float(r["ltp"]),
                "val": val,
                "pnl": pnl,
                "pnl_pct": round(pnl_pct, 1),
                "verdict": verdict,
                "summary": sig["summary"],
                "score": score,
                "pct_vs_200dma": dma200,
                "pct_from_52w_high": dd52,
                "inst_qoq": inst_qoq,
            })

    def _loss_sort_key(item: dict) -> tuple:
        if "HARVEST / EXIT" in item["verdict"] or "TAX-LOSS HARVEST" in item["verdict"]:
            grp = 0
        elif item["sell_qty"] > 0:
            grp = 1
        else:
            grp = 2
        dma = float(item["pct_vs_200dma"]) if item.get("pct_vs_200dma") is not None else 0.0
        dd = float(item["pct_from_52w_high"]) if item.get("pct_from_52w_high") is not None else 0.0
        return (grp, int(item.get("score", 0)), dma, float(item.get("inst_qoq", 0.0)), dd, float(item["pnl"]))

    def _gain_sort_key(item: dict) -> tuple:
        grp = 0 if item["sell_qty"] > 0 else 1
        return (grp, int(item.get("score", 0)), float(item["val"]))

    loss_rows.sort(key=_loss_sort_key)
    gain_rows.sort(key=_gain_sort_key)
    return loss_rows, gain_rows


_ACRONYM_TOKENS = {
    "M&M", "TCS", "HDFC", "ICICI", "SBI", "IDFC", "IRCTC", "IRFC", "IEX", "NTPC",
    "GAIL", "BHEL", "BEL", "HEG", "PCBL", "JSW", "JSL", "L&T", "ETF", "BEES",
    "PSU", "IT", "PNB", "NHPC", "ONGC", "NMDC", "SAIL", "IOC", "BPCL", "HPCL",
    "MRPL", "OIL", "RECL", "PFC", "IIFL", "RBL", "MCX", "BSE", "CDSL", "CAMS",
}


def _format_company_name(raw: object, fallback_sym: str = "") -> str:
    txt = str(raw or "").strip()
    if not txt or txt.upper() in ("NONE", "NAN", "NULL", fallback_sym.upper()):
        return fallback_sym
    if txt.isupper():
        words = []
        for w in txt.split():
            if w in _ACRONYM_TOKENS:
                words.append(w)
            elif len(w) <= 3 and w.isalpha() and w not in {"AND", "THE", "FOR", "OF"}:
                words.append(w)
            else:
                words.append(w.title())
        return " ".join(words)
    return txt


def _build_stock_identity_lookup(
    eq: pd.DataFrame,
    fund_map: dict[str, dict],
    ledger_per_sym: dict[str, dict] | None = None,
) -> tuple[dict[tuple[str, str], dict], dict[str, dict]]:
    """Resolve full company_name, ISIN, and broker short names across ICICI/Zerodha/NSE/Screener."""
    lmap = ledger_per_sym or {}
    by_isin_name: dict[str, str] = {}
    by_sym_isin: dict[str, str] = {}
    by_sym_name: dict[str, str] = {}
    codes_by_sym: dict[str, dict[str, str]] = {}

    if eq is not None and not eq.empty:
        has_bsym = "broker_symbol" in eq.columns
        has_isin = "isin" in eq.columns
        for _, r in eq.iterrows():
            sym = str(r.get("symbol") or "").strip().upper()
            if not sym:
                continue
            brk = str(r.get("broker") or "").strip()
            bsym = str(r.get("broker_symbol") or sym).strip().upper() if has_bsym else sym
            isin = str(r.get("isin") or "").strip().upper() if has_isin else ""
            if isin in ("NONE", "NAN"):
                isin = ""
            raw_name = str(r.get("name") or "").strip()
            if raw_name and raw_name.upper() != sym and raw_name.upper() != bsym:
                formatted = _format_company_name(raw_name, sym)
                by_sym_name.setdefault(sym, formatted)
                if isin:
                    by_isin_name.setdefault(isin, formatted)
            if isin:
                by_sym_isin.setdefault(sym, isin)
            if brk:
                codes_by_sym.setdefault(sym, {})[brk] = bsym

    for sym_k, info in lmap.items():
        s_u = str(sym_k).upper()
        isin_l = str(info.get("isin") or "").strip().upper()
        cname_l = str(info.get("company_name") or "").strip()
        icici_c = str(info.get("icici_code") or "").strip().upper()
        if isin_l:
            by_sym_isin.setdefault(s_u, isin_l)
        if cname_l:
            formatted = _format_company_name(cname_l, s_u)
            by_sym_name.setdefault(s_u, formatted)
            if isin_l:
                by_isin_name.setdefault(isin_l, formatted)
        if icici_c:
            codes_by_sym.setdefault(s_u, {}).setdefault("ICICI Direct", icici_c)

    for sym_k, f in (fund_map or {}).items():
        s_u = str(sym_k).upper()
        isin_f = str(f.get("isin") or "").strip().upper()
        cname_f = str(f.get("company_name") or f.get("scr_company_name") or "").strip()
        if isin_f and isin_f not in ("NONE", "NAN"):
            by_sym_isin.setdefault(s_u, isin_f)
        if cname_f:
            formatted = _format_company_name(cname_f, s_u)
            by_sym_name.setdefault(s_u, formatted)
            if isin_f:
                by_isin_name.setdefault(isin_f, formatted)

    by_pair: dict[tuple[str, str], dict] = {}
    by_sym: dict[str, dict] = {}
    all_syms = set(by_sym_name.keys()) | set(by_sym_isin.keys()) | set(codes_by_sym.keys()) | {
        str(k).upper() for k in (fund_map or {}).keys()
    }
    for sym in all_syms:
        isin = by_sym_isin.get(sym, "")
        cname = by_sym_name.get(sym) or (by_isin_name.get(isin) if isin else "") or sym
        bmap = codes_by_sym.get(sym, {})
        code_parts = [
            f"{('Kite' if 'zerodha' in b.lower() else 'ICICI' if 'icici' in b.lower() else b)}: {c}"
            for b, c in sorted(bmap.items())
        ]
        by_sym[sym] = {
            "company_name": cname,
            "isin": isin,
            "broker_symbol": next(iter(bmap.values()), sym) if len(bmap) == 1 else sym,
            "broker_codes": bmap,
            "broker_codes_str": " · ".join(code_parts),
        }
        for brk, bsym in bmap.items():
            by_pair[(sym, brk)] = {
                "company_name": cname,
                "isin": isin,
                "broker_symbol": bsym,
                "broker_codes": bmap,
                "broker_codes_str": f"{'Kite' if 'zerodha' in brk.lower() else 'ICICI' if 'icici' in brk.lower() else brk}: {bsym}",
            }

    return by_pair, by_sym


def _fifo_tax_info(sym: str, broker: str, ledger_per_sym: dict[str, dict]) -> dict:
    if broker != "ICICI Direct":
        return {"tax_lot_note": "", "ltcg_qty": 0, "stcg_qty": 0, "is_sip_active": False}
    info = ledger_per_sym.get(str(sym).upper())
    if not info:
        return {"tax_lot_note": "", "ltcg_qty": 0, "stcg_qty": 0, "is_sip_active": False}
    ltcg_q = int(info.get("ltcg_qty", 0))
    stcg_q = int(info.get("stcg_qty", 0))
    parts = []
    if ltcg_q > 0:
        parts.append(f"LTCG {ltcg_q}")
    if stcg_q > 0:
        parts.append(f"STCG {stcg_q}")
    if info.get("is_sip_active"):
        parts.append("ICICI SIP")
    return {
        "tax_lot_note": " · ".join(parts),
        "ltcg_qty": ltcg_q,
        "stcg_qty": stcg_q,
        "is_sip_active": bool(info.get("is_sip_active")),
    }


def _classify_sip_decision(
    sym: str,
    row: dict,
    fund: dict | None,
    q_eval: dict | None,
    unique_eq_count: int,
    net_worth_base: float,
    is_dup: bool = False,
) -> dict:
    """Apply Guideline 5: separate fresh SIP decision (`CONTINUE`/`PAUSE`/`STOP`) from share exits."""
    f = fund or {}
    qe = q_eval or {}
    asset = str(row.get("asset") or "Direct Equity")
    act_kind = str(row.get("action_kind") or "HOLD").upper()
    q_kind = str(qe.get("action_kind") or "HOLD").upper()
    q_call = str(qe.get("final_call") or "")
    q_score = int(qe.get("score") or 0)
    qual_score = qe.get("quality_score")
    traj = str(qe.get("trajectory") or "")
    val = float(row.get("val") or 0.0)
    is_sip = bool(row.get("is_sip_active"))
    pct_nw = (val / net_worth_base * 100.0) if net_worth_base > 0 else 0.0

    if asset != "Direct Equity":
        return {
            "sip_kind": "CONTINUE",
            "sip_call": "SIP: CONTINUE",
            "sip_reason": "Core index/ETF diversifier — accumulate per goal allocation",
        }

    if act_kind == "SELL" or q_kind == "SELL" or f.get("eps_negative") or q_score < 40:
        return {
            "sip_kind": "STOP",
            "sip_call": "SIP: STOP",
            "sip_reason": "Deteriorating earnings/ROCE — stop SIP & exit existing shares",
        }

    if is_dup:
        return {
            "sip_kind": "STOP",
            "sip_call": "SIP: STOP",
            "sip_reason": "Cross-account duplicate — consolidate in one PAN before adding",
        }

    if traj == "STRUCTURAL DETERIORATION" or (q_kind == "TRIM" and qual_score is not None and qual_score < 55):
        return {
            "sip_kind": "STOP",
            "sip_call": "SIP: STOP",
            "sip_reason": "Declining ROCE/margins — stop new SIP additions",
        }

    pe = f.get("pe")
    sec_pe = f.get("sector_pe")
    dd = f.get("pct_from_52w_high")
    expensive = (
        q_call == "PART-TRIM 25%"
        or (pe is not None and pe > 65 and (dd is None or dd > -10.0))
        or (pe is not None and sec_pe is not None and sec_pe > 0 and pe > sec_pe * 1.4)
    )
    if expensive:
        return {
            "sip_kind": "PAUSE",
            "sip_call": "SIP: PAUSE",
            "sip_reason": "Expensive valuation — pause fresh SIPs while holding/trimming shares",
        }

    if pct_nw >= 8.0:
        return {
            "sip_kind": "PAUSE",
            "sip_call": "SIP: PAUSE",
            "sip_reason": f"Concentration {pct_nw:.1f}% >= 8% NW cap — halt further buys",
        }

    if q_kind in ("TRIM", "VERIFY") or traj == "CYCLICAL WEAKNESS" or q_score < 65:
        return {
            "sip_kind": "PAUSE",
            "sip_call": "SIP: PAUSE",
            "sip_reason": "Weak earnings/cyclical uncertainty — pause SIP & monitor quarters",
        }

    if unique_eq_count > 20 and (is_sip or val < 25000.0):
        return {
            "sip_kind": "PAUSE",
            "sip_call": "SIP: PAUSE",
            "sip_reason": "Good business, but >20 stock cap — route fresh SIPs to Direct MFs",
        }

    return {
        "sip_kind": "CONTINUE",
        "sip_call": "SIP: CONTINUE",
        "sip_reason": "Strong quality & reasonable valuation — eligible for continued SIP",
    }


def _build_sector_summary(
    eq: pd.DataFrame,
    fund_map: dict[str, dict],
    row_by_sym: dict[str, dict],
    net_worth_base: float,
) -> tuple[list[dict], list[dict]]:
    """Aggregate Direct Equity exposure by NSE industry/sector for Rule C concentration checks."""
    if eq is None or eq.empty:
        return [], []
    deq = eq[eq["asset_class"] == "Direct Equity"]
    if deq.empty:
        return [], []

    by_sym = deq.groupby("symbol").agg(
        invested=("invested_value", "sum"),
        val=("current_value", "sum"),
        pnl=("unrealized_pnl", "sum"),
    ).reset_index()
    total_eq_val = float(by_sym["val"].sum() or 0.0)

    grouped: dict[str, dict] = {}
    for _, sr in by_sym.iterrows():
        sym = str(sr["symbol"] or "").strip().upper()
        if not sym:
            continue
        sector = str((fund_map.get(sym) or {}).get("industry") or "Unclassified").strip() or "Unclassified"
        entry = grouped.setdefault(
            sector,
            {
                "sector": sector,
                "stock_count": 0,
                "invested": 0.0,
                "val": 0.0,
                "pnl": 0.0,
                "stocks": [],
                "sell_trim_count": 0,
                "stop_sip_count": 0,
            },
        )
        r_meta = row_by_sym.get(sym) or {}
        act_kind = str(r_meta.get("action_kind") or "HOLD").upper()
        sip_kind = str(r_meta.get("sip_kind") or "PAUSE").upper()
        entry["stock_count"] += 1
        entry["invested"] += float(sr["invested"] or 0.0)
        entry["val"] += float(sr["val"] or 0.0)
        entry["pnl"] += float(sr["pnl"] or 0.0)
        entry["stocks"].append({
            "symbol": sym,
            "val": float(sr["val"] or 0.0),
            "action_kind": act_kind,
            "sip_kind": sip_kind,
        })
        if act_kind in ("SELL", "TRIM"):
            entry["sell_trim_count"] += 1
        if sip_kind == "STOP":
            entry["stop_sip_count"] += 1

    rows: list[dict] = []
    alerts: list[dict] = []
    for sec, g in grouped.items():
        val_f = g["val"]
        inv_f = g["invested"]
        pnl_f = g["pnl"]
        pct_eq = (val_f / total_eq_val * 100.0) if total_eq_val > 0 else 0.0
        pct_nw = (val_f / net_worth_base * 100.0) if net_worth_base > 0 else 0.0
        pnl_pct = (pnl_f / inv_f * 100.0) if inv_f > 0 else 0.0
        g["stocks"].sort(key=lambda x: -x["val"])
        is_crit = (pct_eq >= 20.0) or (g["stock_count"] >= 4 and pct_eq >= 10.0)
        is_watch = (not is_crit) and (pct_eq >= 12.0 or g["stock_count"] >= 3)
        status = "HIGH (>20% / >=4)" if is_crit else ("WATCH (12-20% / >=3)" if is_watch else "BALANCED")
        item = {
            **g,
            "pct_eq": round(pct_eq, 1),
            "pct_nw": round(pct_nw, 1),
            "pnl_pct": round(pnl_pct, 1),
            "status": status,
            "alert": is_crit or is_watch,
            "is_crit": is_crit,
        }
        rows.append(item)
        if item["alert"]:
            alerts.append(item)

    rows.sort(key=lambda x: (-x["val"], -x["stock_count"], x["sector"]))
    alerts.sort(key=lambda x: (-int(x["is_crit"]), -x["val"]))
    return rows, alerts


def build_stocks_data(
    holdings: pd.DataFrame,
    profile: dict,
    ref_date: date,
    fundamentals: dict[str, dict] | None = None,
    investable_net_worth: float | None = None,
    ledger_stats: dict | None = None,
    verifications: dict[str, dict] | None = None,
    sector_kpis: dict[str, dict] | None = None,
) -> dict:
    """Compute structured Stocks & ETFs recommendations, guardrails, and broker action payloads."""
    if holdings.empty:
        return {"ref_date": str(ref_date), "empty": True, "reason": "No holdings found."}

    eq = holdings[~holdings.apply(is_mutual_fund_row, axis=1)].copy()
    if eq.empty:
        return {"ref_date": str(ref_date), "empty": True, "reason": "No Stock/ETF holdings found."}

    fund_map = fundamentals or {}
    sk_map = sector_kpis or {}
    verif_map = enrich_verifications_with_freshness(verifications or {})
    ledger_per_sym = (ledger_stats or {}).get("per_symbol", {}) if (ledger_stats or {}).get("available") else {}
    id_by_pair, id_by_sym = _build_stock_identity_lookup(eq, fund_map, ledger_per_sym)
    cross_plans_raw = plan_cross_account_exits(holdings, fund_map, profile)
    dup_syms = {p["symbol"] for p in cross_plans_raw}

    per_acct = eq.groupby(["symbol", "broker"]).agg(
        qty=("qty", "sum"),
        ltp=("current_price", "first"),
        invested=("invested_value", "sum"),
        val=("current_value", "sum"),
        pnl=("unrealized_pnl", "sum"),
        asset=("asset_class", "first"),
    ).reset_index()

    non_dup = per_acct[~per_acct["symbol"].isin(dup_syms)]
    loss_tails_raw, micro_gains_raw = _classify_micro_stocks(non_dup, fund_map, profile)

    direct_eq_only = eq[eq["asset_class"] == "Direct Equity"]
    unique_eq_count = int(direct_eq_only["symbol"].nunique())
    net_worth_base = float(investable_net_worth or holdings["current_value"].sum() or 0.0)
    by_sym_eq = direct_eq_only.groupby("symbol").agg(
        val=("current_value", "sum"),
        ltp=("current_price", "first"),
    ).reset_index()

    core = non_dup[non_dup["val"] >= 25000].sort_values("val", ascending=False)
    full_exit_syms: set[str] = set()
    pre_exit_candidates: list[tuple[str, str, str]] = []

    cross_accounts: list[dict] = []
    for p in cross_plans_raw:
        s = p["self_leg"]
        w = p["spouse_leg"]
        sell_ltp = float((p["spouse_leg"] or {}).get("ltp") or (s or {}).get("ltp") or 0.0) if is_spouse_bucket(p.get("sell_broker_raw", ""), profile) else float((s or {}).get("ltp") or (w or {}).get("ltp") or 0.0)
        if p["sell_qty"] > 0:
            sell_amt = p["sell_qty"] * sell_ltp
            action_kind = "TRIM" if "PART-EXIT" in p["action"] else "SELL"
            sell_note = f"**SELL {p['sell_qty']}** (~Rs. {sell_amt:,.0f} · {p['sell_broker']})"
            pre_exit_candidates.append((p["symbol"], p["action"], p["rationale"]))
            target_broker = p.get("sell_broker_raw", "-") if p.get("sell_broker_raw", "-") != "-" else ("Zerodha" if "Zerodha" in p["sell_broker"] else "ICICI Direct")
            order_qty = p["sell_qty"]
        else:
            part_amt = p["part_qty"] * (s["ltp"] if s else 0.0)
            sell_amt = part_amt
            action_kind = "HOLD"
            primary_brk = s.get("broker", "Primary") if s else "Primary"
            sell_note = f"**HOLD** (opt. trim {p['part_qty']} sh / ~Rs. {part_amt:,.0f} {primary_brk})"
            target_broker = primary_brk
            order_qty = p["part_qty"]

        self_tax_broker = s.get("broker", "ICICI Direct") if s else "ICICI Direct"
        self_tax = _fifo_tax_info(p["symbol"], self_tax_broker, ledger_per_sym)
        ident = id_by_sym.get(p["symbol"], {})
        cross_accounts.append({
            **p,
            "company_name": ident.get("company_name") or p["symbol"],
            "isin": ident.get("isin") or "",
            "broker_symbol": ident.get("broker_symbol") or p["symbol"],
            "broker_codes_str": ident.get("broker_codes_str") or "",
            "s_str": f"{s['qty']:.0f} / Rs. {s['val']:,.0f} / Rs. {s['pnl']:+,.0f}" if s else "-",
            "w_str": f"{w['qty']:.0f} / Rs. {w['val']:,.0f} / Rs. {w['pnl']:+,.0f}" if w else "-",
            "sell_ltp": sell_ltp,
            "sell_amt": sell_amt,
            "sell_note": sell_note,
            "action_kind": action_kind,
            "target_broker": target_broker,
            "order_qty": order_qty,
            "ai_verdict": extract_ai_verdict_gist(verif_map.get(p["symbol"])),
            **self_tax,
        })
    cross_accounts.sort(
        key=lambda x: (
            0 if x["action_kind"] == "SELL" else (1 if x["action_kind"] == "TRIM" else 2),
            x["symbol"],
        )
    )

    loss_by_bucket: dict[str, float] = {}
    loss_tails: list[dict] = []
    for r in loss_tails_raw:
        b_short = short_bucket_label(str(r["broker"]), profile)
        if r["sell_qty"] > 0:
            sell_amt = r["sell_qty"] * r["ltp"]
            action_cell = f"**SELL {r['sell_qty']}/{r['qty']}** (~Rs. {sell_amt:,.0f})"
            loss_by_bucket[r["broker"]] = loss_by_bucket.get(r["broker"], 0.0) + r["est_loss_booked"]
            act = "HARVEST / EXIT" if r["sell_qty"] == r["qty"] else "REVIEW / TRIM (50%)"
            action_kind = "SELL" if r["sell_qty"] == r["qty"] else "TRIM"
            pre_exit_candidates.append((r["symbol"], act, r["summary"]))
            if r["sell_qty"] == r["qty"]:
                full_exit_syms.add(r["symbol"])
        else:
            sell_amt = 0.0
            action_cell = f"**HOLD** (0/{r['qty']} sell)"
            action_kind = "HOLD"
        tax_info = _fifo_tax_info(r["symbol"], r["broker"], ledger_per_sym)
        ident = id_by_pair.get((r["symbol"], r["broker"])) or id_by_sym.get(r["symbol"]) or {}
        loss_tails.append({
            **r,
            "company_name": ident.get("company_name") or r["symbol"],
            "isin": ident.get("isin") or "",
            "broker_symbol": ident.get("broker_symbol") or r["symbol"],
            "b_short": b_short,
            "sell_amt": sell_amt,
            "action_cell": action_cell,
            "action_kind": action_kind,
            "ai_verdict": extract_ai_verdict_gist(verif_map.get(r["symbol"])),
            **tax_info,
        })

    micro_gains: list[dict] = []
    for r in micro_gains_raw:
        b_short = short_bucket_label(str(r["broker"]), profile)
        if r["sell_qty"] > 0:
            sell_amt = r["sell_qty"] * r["ltp"]
            topup_amt = 0.0
            topup_sh = 0
            action_cell = f"**SELL {r['sell_qty']}/{r['qty']}** (~Rs. {sell_amt:,.0f})"
            action_kind = "SELL"
            pre_exit_candidates.append((r["symbol"], "PRUNE / EXIT", r["summary"]))
            full_exit_syms.add(r["symbol"])
        else:
            sell_amt = 0.0
            topup_amt = max(0.0, 25000.0 - r["val"])
            topup_sh = math.ceil(topup_amt / r["ltp"]) if r["ltp"] > 0 else 0
            action_cell = f"**HOLD** (or **INVEST +Rs. {topup_amt:,.0f}** / ~{topup_sh} sh in Direct/Zerodha)"
            action_kind = "INVEST"
        tax_info = _fifo_tax_info(r["symbol"], r["broker"], ledger_per_sym)
        ident = id_by_pair.get((r["symbol"], r["broker"])) or id_by_sym.get(r["symbol"]) or {}
        micro_gains.append({
            **r,
            "company_name": ident.get("company_name") or r["symbol"],
            "isin": ident.get("isin") or "",
            "broker_symbol": ident.get("broker_symbol") or r["symbol"],
            "b_short": b_short,
            "sell_amt": sell_amt,
            "topup_amt": topup_amt,
            "topup_sh": topup_sh,
            "action_cell": action_cell,
            "action_kind": action_kind,
            "ai_verdict": extract_ai_verdict_gist(verif_map.get(r["symbol"])),
            **tax_info,
        })

    core_positions: list[dict] = []
    for _, r in core.iterrows():
        b_short = short_bucket_label(str(r["broker"]), profile)
        sym = r["symbol"]
        qty = int(round(float(r["qty"])))
        ltp = float(r["ltp"])
        val = float(r["val"])
        pnl = float(r["pnl"])
        invested = float(r.get("invested") or max(0.0, val - pnl))
        avg_price = (invested / qty) if qty > 0 and invested > 0 else ltp
        pnl_pct = (pnl / invested * 100.0) if invested > 0 else 0.0
        fund = fund_map.get(sym)
        sell_qty = 0
        sell_amt = 0.0

        if r["asset"] != "Direct Equity":
            rec = f"**HOLD** ({qty} sh · Core Diversifier/Index)"
            verdict = "ETF / Index"
            summary = ""
            sig_str = "[ETF / Index]"
            action_kind = "HOLD"
            score = 99
        else:
            sig = assess_stock_signal(fund, is_loss=(pnl < 0), is_micro=False)
            verdict = sig["verdict"]
            summary = sig["summary"]
            score = int(sig["score"]) if sig.get("score") is not None else 0
            sig_str = _md_cell(f"[{verdict}] {summary}")
            pe = (fund or {}).get("pe")
            dd = (fund or {}).get("pct_from_52w_high")
            if "WATCH / WEAK" in verdict and pnl < 0:
                rec = f"**SELL ALL {qty}/{qty}** (Rs. {val:,.0f} · Harvest Loss)"
                action_kind = "SELL"
                sell_qty = qty
                sell_amt = val
                full_exit_syms.add(sym)
                pre_exit_candidates.append((sym, "SELL ALL (Weak/Loss)", summary))
            elif fund and fund.get("eps_negative"):
                rec = f"**SELL ALL {qty}/{qty}** (Rs. {val:,.0f} · Reallocate in {b_short.split()[0]})"
                action_kind = "SELL"
                sell_qty = qty
                sell_amt = val
                full_exit_syms.add(sym)
                pre_exit_candidates.append((sym, "SELL ALL (NegEPS)", summary))
            elif pe is not None and pe > 65 and (dd is None or dd > -10.0) and pnl > 15000:
                trim_qty = max(1, math.ceil(qty * 0.25))
                trim_val = trim_qty * ltp
                rec = f"**HOLD / PART-TRIM {trim_qty}/{qty}** (~Rs. {trim_val:,.0f} · Rich P/E near peak)"
                action_kind = "TRIM"
                sell_qty = trim_qty
                sell_amt = trim_val
                pre_exit_candidates.append((sym, f"PART-TRIM {trim_qty}/{qty}", summary))
            elif "WATCH / WEAK" in verdict:
                rec = f"**SELL / VERIFY {qty}/{qty}** (Rs. {val:,.0f})"
                action_kind = "SELL"
                sell_qty = qty
                sell_amt = val
                pre_exit_candidates.append((sym, "SELL / VERIFY (Weak)", summary))
            else:
                rec = f"**HOLD** ({qty} sh)"
                action_kind = "HOLD"

        tax_info = _fifo_tax_info(sym, r["broker"], ledger_per_sym)
        ident = id_by_pair.get((sym, str(r["broker"]))) or id_by_sym.get(sym) or {}
        core_positions.append({
            "symbol": sym,
            "company_name": ident.get("company_name") or sym,
            "isin": ident.get("isin") or "",
            "broker_symbol": ident.get("broker_symbol") or sym,
            "broker": r["broker"],
            "b_short": b_short,
            "asset": r["asset"],
            "qty": qty,
            "avg_price": round(avg_price, 2),
            "invested": round(invested, 0),
            "ltp": ltp,
            "val": val,
            "pnl": pnl,
            "pnl_pct": round(pnl_pct, 1),
            "rec": rec,
            "verdict": verdict,
            "summary": summary,
            "sig_str": sig_str,
            "score": score,
            "action_kind": action_kind,
            "sell_qty": sell_qty,
            "sell_amt": sell_amt,
            "ai_verdict": extract_ai_verdict_gist(verif_map.get(sym)),
            **tax_info,
        })

    core_positions.sort(
        key=lambda x: (
            0 if x["action_kind"] == "SELL" else (1 if x["action_kind"] == "TRIM" else (2 if x["asset"] == "Direct Equity" else 3)),
            int(x.get("score", 99)),
            -float(x["val"]),
            x["symbol"],
        )
    )

    conc_alerts: list[dict] = []
    conc_hits = (
        by_sym_eq[by_sym_eq["val"] > 0.08 * net_worth_base].sort_values("val", ascending=False)
        if net_worth_base > 0
        else pd.DataFrame()
    )
    if not conc_hits.empty:
        for _, c_row in conc_hits.iterrows():
            excess = float(c_row["val"]) - 0.08 * net_worth_base
            trim_sh = math.ceil(excess / float(c_row["ltp"])) if float(c_row["ltp"]) > 0 else 0
            pct_nw = float(c_row["val"]) / net_worth_base * 100.0
            conc_alerts.append({
                "symbol": str(c_row["symbol"]),
                "pct_nw": pct_nw,
                "val": float(c_row["val"]),
                "trim_sh": trim_sh,
                "excess": excess,
            })

    top_holding = None
    if not by_sym_eq.empty and net_worth_base > 0:
        top_row = by_sym_eq.sort_values("val", ascending=False).iloc[0]
        top_holding = {
            "symbol": str(top_row["symbol"]),
            "pct_nw": float(top_row["val"]) / net_worth_base * 100.0,
            "val": float(top_row["val"]),
        }

    # Map each symbol's holding/order metadata so Tab 4 (AI Exit Audit) can evaluate quantitative calls & actions
    holding_lookup: dict[str, dict] = {}
    for row_list in (loss_tails, micro_gains, core_positions, cross_accounts):
        for r in row_list:
            sym_k = str(r.get("symbol") or "").upper()
            if not sym_k or sym_k in holding_lookup:
                continue
            if "sell_broker_raw" in r:
                brk = r.get("target_broker") or r.get("sell_broker_raw") or "ICICI Direct"
                leg = r.get("spouse_leg") if is_spouse_bucket(str(brk), profile) else r.get("self_leg")
                leg = leg or r.get("self_leg") or r.get("spouse_leg") or {}
                qty_v = int(round(float(leg.get("qty") or r.get("order_qty") or 0)))
                val_v = float(leg.get("val") or 0.0)
                pnl_v = float(leg.get("pnl") or 0.0)
                ltp_v = float(r.get("sell_ltp") or leg.get("ltp") or 0.0)
                b_sh = short_bucket_label(str(brk), profile)
            else:
                brk = str(r.get("broker") or "ICICI Direct")
                b_sh = str(r.get("b_short") or short_bucket_label(brk, profile))
                qty_v = int(r.get("qty") or 0)
                val_v = float(r.get("val") or 0.0)
                pnl_v = float(r.get("pnl") or 0.0)
                ltp_v = float(r.get("ltp") or 0.0)
            holding_lookup[sym_k] = {
                "company_name": str(r.get("company_name") or (id_by_sym.get(sym_k) or {}).get("company_name") or sym_k),
                "isin": str(r.get("isin") or (id_by_sym.get(sym_k) or {}).get("isin") or ""),
                "broker_symbol": str(r.get("broker_symbol") or (id_by_sym.get(sym_k) or {}).get("broker_symbol") or sym_k),
                "broker_codes_str": str((id_by_sym.get(sym_k) or {}).get("broker_codes_str") or ""),
                "broker": brk,
                "b_short": b_sh,
                "qty": qty_v,
                "ltp": ltp_v,
                "val": val_v,
                "pnl": pnl_v,
                "sell_qty": int(r.get("sell_qty") or 0),
                "sell_amt": float(r.get("sell_amt") or 0.0),
                "action_kind": str(r.get("action_kind") or "HOLD"),
                "tax_lot_note": str(r.get("tax_lot_note") or ""),
            }

    def _enrich_ai_with_quant(sym_k: str, row_ctx: dict) -> tuple[dict | None, dict]:
        ai_raw = verif_map.get(sym_k)
        q_eval = evaluate_pre_exit_quantitatively(
            sym_k,
            fund_map.get(sym_k),
            ai_raw,
            row_ctx,
            sector_kpis=sk_map.get(sym_k),
        )
        ai_v = extract_ai_verdict_gist(ai_raw)
        if ai_v is not None:
            ai_v["quant_call"] = q_eval["final_call"]
            ai_v["quant_score"] = q_eval["score"]
            ai_v["quant_action_kind"] = q_eval["action_kind"]
            ai_v["consistency_kind"] = q_eval["consistency_kind"]
            ai_v["coverage_pct"] = q_eval["coverage_pct"]
            ai_v["quality_score"] = q_eval["quality_score"]
            ai_v["trajectory"] = q_eval["trajectory"]
            ai_v["valuation_label"] = q_eval["valuation_label"]
        return ai_v, q_eval

    row_by_sym: dict[str, dict] = {}
    for row_list in (loss_tails, micro_gains, core_positions, cross_accounts):
        is_dup_list = row_list is cross_accounts
        for r in row_list:
            sym_k = str(r.get("symbol") or "").upper()
            ctx = holding_lookup.get(sym_k, r)
            ai_v, q_eval = _enrich_ai_with_quant(sym_k, ctx)
            f_sym = fund_map.get(sym_k) or {}
            asset_lbl = str(r.get("asset") or "Direct Equity")
            sector = (
                str(f_sym.get("industry") or "Unclassified").strip() or "Unclassified"
                if asset_lbl == "Direct Equity"
                else "ETF / Gold / Index"
            )
            sip_dec = _classify_sip_decision(
                sym_k,
                r,
                f_sym,
                q_eval,
                unique_eq_count=unique_eq_count,
                net_worth_base=net_worth_base,
                is_dup=is_dup_list,
            )
            r["ai_verdict"] = ai_v
            r["quant_eval"] = q_eval
            r["sector"] = sector
            r.update(sip_dec)
            row_by_sym.setdefault(sym_k, r)

    sector_summary, sector_alerts = _build_sector_summary(
        eq=eq,
        fund_map=fund_map,
        row_by_sym=row_by_sym,
        net_worth_base=net_worth_base,
    )

    pre_exit_prompts: list[dict] = []
    seen_p: set[str] = set()
    for sym, act, sig_sum in pre_exit_candidates:
        if sym in seen_p:
            continue
        seen_p.add(sym)
        ctx = holding_lookup.get(sym, {})
        ai_v, q_eval = _enrich_ai_with_quant(sym, ctx)
        pre_exit_prompts.append({
            "symbol": sym,
            "act": act,
            "sig_sum": sig_sum,
            "ai_verdict": ai_v,
            "quant_eval": q_eval,
            "holding": ctx,
            "prompt": (
                f"Is {sym}'s weakness caused by a temporary industry cycle (with ROCE > 15% and intact market share) "
                f"or permanent business deterioration? List the 2 quarterly KPIs to verify on Screener/BSE before exiting."
            ),
        })
    pre_exit_prompts.sort(
        key=lambda item: (
            0 if item["quant_eval"]["action_kind"] == "SELL"
            else (1 if item["quant_eval"]["action_kind"] == "TRIM"
                  else (2 if item["quant_eval"]["action_kind"] == "VERIFY" else 3)),
            int(item["quant_eval"]["score"]),
            item["symbol"],
        )
    )

    brokers_present = sorted(holdings["broker"].astype(str).unique())

    return {
        "ref_date": str(ref_date),
        "empty": False,
        "tax_buckets_banner": _format_tax_buckets_banner(brokers_present, profile),
        "unique_eq_count": unique_eq_count,
        "full_exit_count": len(full_exit_syms),
        "projected_eq_count": unique_eq_count - len(full_exit_syms),
        "stock_cap_alert": unique_eq_count > 20,
        "conc_alerts": conc_alerts,
        "top_holding": top_holding,
        "cross_accounts": cross_accounts,
        "loss_tails": loss_tails,
        "loss_by_bucket": loss_by_bucket,
        "micro_gains": micro_gains,
        "core_positions": core_positions,
        "sector_summary": sector_summary,
        "sector_alerts": sector_alerts,
        "pre_exit_prompts": pre_exit_prompts,
        "verifications": verif_map,
    }


def _fmt_ai_md(ai_v: dict | None) -> str:
    if not ai_v:
        return ""
    stale = " · Stale >7d" if ai_v.get("is_stale") else ""
    q_call = ai_v.get("quant_call")
    q_score = ai_v.get("quant_score")
    cov = ai_v.get("coverage_pct")
    cov_str = f" · Cov {cov}%" if cov is not None else ""
    if q_call and q_call != ai_v.get("call") and ai_v.get("consistency_kind") in (
        "HEDGED_RESOLVED", "QUANT_OVERRIDE", "QUANT_OVERRIDE_HOLD", "CORE_CONFLICT", "INSUFFICIENT_DATA"
    ):
        return f" · **Quant: {q_call} ({q_score}/100{cov_str})** vs AI {ai_v['call']} ({ai_v['summary']}{stale})"
    return f" · **AI: {ai_v['call']}** (Quant {q_score}/100{cov_str} · {ai_v['summary']}{stale})"


def build_stocks_report(
    holdings: pd.DataFrame,
    profile: dict,
    ref_date: date,
    fundamentals: dict[str, dict] | None = None,
    investable_net_worth: float | None = None,
    ledger_stats: dict | None = None,
    verifications: dict[str, dict] | None = None,
    sector_kpis: dict[str, dict] | None = None,
) -> str:
    """Build a Markdown Stocks & ETFs action report with IPS guardrails and exact share plans."""
    data = build_stocks_data(
        holdings,
        profile,
        ref_date,
        fundamentals=fundamentals,
        investable_net_worth=investable_net_worth,
        ledger_stats=ledger_stats,
        verifications=verifications,
        sector_kpis=sector_kpis,
    )
    lines: list[str] = [
        f"# Stocks & ETFs Action Report ({ref_date})",
        "",
        data.get("tax_buckets_banner") or _format_tax_buckets_banner([], profile),
    ]
    if data.get("empty"):
        lines.append(f"\n{data['reason']}")
        return "\n".join(lines)

    lines.extend(["", "## Portfolio Guardrails (IPS Compliance)", ""])
    if data["stock_cap_alert"]:
        lines.append(
            f"- **[STOCK COUNT CAP ALERT]** You hold **{data['unique_eq_count']}** unique Direct Equity stocks "
            f"(IPS target: **15–20**). Completing all recommended full exits removes **{data['full_exit_count']}** stocks → **{data['projected_eq_count']}** remaining; "
            f"pause new stock buys and consolidate remaining micro-lots."
        )
    else:
        lines.append(f"- **Stock Count Cap (`15–20` Target):** Within target (**{data['unique_eq_count']}** unique stocks).")

    if data["conc_alerts"]:
        for c in data["conc_alerts"]:
            lines.append(
                f"- **[CONCENTRATION ALERT (> 8%)]** `{c['symbol']}` is **{c['pct_nw']:.1f}%** of investable assets "
                f"(Rs. {c['val']:,.0f}); trim **~{c['trim_sh']} shares** (~Rs. {c['excess']:,.0f}) to restore `<= 8%`."
            )
    elif data["top_holding"]:
        top = data["top_holding"]
        lines.append(
            f"- **Single-Stock Concentration (`<= 8%` Cap):** Passed — largest Direct Equity `{top['symbol']}` "
            f"is **{top['pct_nw']:.1f}%** (Rs. {top['val']:,.0f})."
        )

    loss_tails = data["loss_tails"]
    lines.extend([
        "",
        f"## A. Tax-Loss Harvesting & Quality-Dip Review (< Rs. 25k, Loss < 0 | {len(loss_tails)} Non-Overlap Stocks)",
        "",
        "> **Priority Order:** `SELL` / `TRIM` stocks grouped at the top; `HOLD` stocks ordered by risk of deteriorating into `REVIEW / TRIM` (lowest score & weakest trend/drawdown first).",
        "",
        "| Symbol | Tax Bucket | Qty | Action (Hold / Sell Qty & Amt) | Value (Rs.) | P&L (Rs.) | Verdict | Signals & AI Gist |",
        "| :--- | :--- | ---: | :--- | ---: | ---: | :--- | :--- |",
    ])
    for r in loss_tails:
        sig_txt = f"{r['summary']} · {r['tax_lot_note']}" if r.get("tax_lot_note") else r["summary"]
        sig_txt += _fmt_ai_md(r.get("ai_verdict"))
        lines.append(
            f"| **{r['symbol']}** | {r['b_short']} | {r['qty']} | {r['action_cell']} | {r['val']:,.0f} | "
            f"{r['pnl']:+,.0f} | **{r['verdict']}** | {_md_cell(sig_txt)} |"
        )

    loss_by_bucket = data["loss_by_bucket"]
    bucket_parts = [
        f"{short_bucket_label(brk, profile)} = **Rs. {amt:,.0f}**"
        for brk, amt in sorted(loss_by_bucket.items())
    ] or ["None"]
    lines.append("")
    lines.append(
        "**Harvestable Loss Summary (By Account):** " + " | ".join(bucket_parts)
    )

    micro_gains = data["micro_gains"]
    lines.extend([
        "",
        f"## B. Non-Loss Micro-Positions (< Rs. 25k, P&L >= 0 | {len(micro_gains)} Non-Overlap Stocks)",
        "",
        "> `SELL` / `PRUNE` candidates listed first; `HOLD` / consolidate lots later.",
        "",
        "| Symbol | Tax Bucket | Qty | Action (Hold / Invest / Sell) | Value (Rs.) | P&L (Rs.) | Verdict | Signals & AI Gist |",
        "| :--- | :--- | ---: | :--- | ---: | ---: | :--- | :--- |",
    ])
    for r in micro_gains:
        sig_txt = f"{r['summary']} · {r['tax_lot_note']}" if r.get("tax_lot_note") else r["summary"]
        sig_txt += _fmt_ai_md(r.get("ai_verdict"))
        lines.append(
            f"| **{r['symbol']}** | {r['b_short']} | {r['qty']} | {r['action_cell']} | {r['val']:,.0f} | "
            f"{r['pnl']:+,.0f} | **{r['verdict']}** | {_md_cell(sig_txt)} |"
        )

    core_positions = data["core_positions"]
    lines.extend([
        "",
        f"## C. Core Stock & ETF Positions (>= Rs. 25k, Non-Overlap | {len(core_positions)} Positions)",
        "",
        "> **Where to Invest Next?** `SELL` & `TRIM` candidates listed first (`HOLD` & core ETFs later). Pause fresh direct-stock buys while holding > 20 direct stocks or overweight equity; route new SIPs into low-cost Direct Mutual Funds inside each owner's respective PAN account (avoid transferring Self winners to Spouse PAN due to capital-gains tax + Sec 64(1) clubbing).",
        "",
        "| Symbol | Tax Bucket | Asset Class | Qty | Value (Rs.) | P&L (Rs.) | Recommendation (Hold / Sell Qty & Amt) | Verdict, Signals & AI Gist |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ])
    for r in core_positions:
        sig_txt = f"{r['sig_str']} · {r['tax_lot_note']}" if r.get("tax_lot_note") else r["sig_str"]
        sig_txt += _fmt_ai_md(r.get("ai_verdict"))
        lines.append(
            f"| **{r['symbol']}** | {r['b_short']} | {r['asset']} | {r['qty']} | "
            f"{r['val']:,.0f} | {r['pnl']:+,.0f} | {r['rec']} | {_md_cell(sig_txt)} |"
        )

    cross_accounts = data["cross_accounts"]
    lines.extend([
        "",
        f"## D. Cross-Account Holdings ({len(cross_accounts)} Stocks Across Multiple Accounts — Low Priority / Later Consolidation)",
        "",
        "Low priority for immediate action (non-threat unless weak): separate-PAN low-cost core positions can remain untouched; consolidate small primary-account stubs later when convenient.",
        "",
        "| Symbol | Primary / Small Leg (Qty / Val / P&L) | Core / Spouse Leg (Qty / Val / P&L) | Action | Sell Qty & Amount | Signals & AI Gist | Rationale |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])
    for p in cross_accounts:
        sig_str = _md_cell(f"[{p['signal']['verdict']}] {p['signal']['summary']}")
        if p.get("tax_lot_note"):
            sig_str = _md_cell(f"{sig_str} · ICICI: {p['tax_lot_note']}")
        sig_str = _md_cell(sig_str + _fmt_ai_md(p.get("ai_verdict")))
        lines.append(
            f"| **{p['symbol']}** | {p['s_str']} | {p['w_str']} | `{p['action']}` | {p['sell_note']} | {sig_str} | {_md_cell(p['rationale'])} |"
        )

    if data["pre_exit_prompts"]:
        lines.extend([
            "",
            "## E. Pre-Exit AI Verification Prompts (IPS [1.3.D] — Verify Before Placing Sell Orders)",
            "",
            "> Run this quick sanity check on Screener/BSE before selling `REVIEW / TRIM` or `HARVEST / EXIT` positions:",
            "",
        ])
        for p in data["pre_exit_prompts"]:
            ai_part = _fmt_ai_md(p.get("ai_verdict"))
            lines.append(
                f"- **`{p['symbol']}`** (`{p['act']}` · _{_md_cell(p['sig_sum'])}_){ai_part}: \"{p['prompt']}\""
            )

    return "\n".join(lines) + "\n"


def build_tax_playbook(profile: dict) -> tuple[str, list[tuple[str, str]]]:
    """Generate dynamic tax-saving rules tailored to investor, spouse, and child config."""
    inv = profile.get("investor", {})
    slab = int(float(inv.get("tax_slab_pct", 30)))
    ltcg = float(inv.get("annual_ltcg_exempt_limit", 125000))
    buckets = profile.get("broker_tax_buckets") or DEFAULT_TAX_BUCKETS
    has_children = bool(profile.get("children"))
    spouse_cfg = profile.get("spouse") or {}
    has_spouse = bool(spouse_cfg) or any("spouse" in str(v).lower() or "wife" in str(v).lower() for v in buckets.values())
    has_wife_word = any("wife" in str(v).lower() for v in buckets.values())

    rules: list[tuple[str, str]] = [
        (
            "Arbitrage & Equity MFs Over Bank FDs",
            f"For 1–3 yr near-term goals, Direct Arbitrage MFs qualify for Equity LTCG (0% up to Rs. {ltcg:,.0f}/yr) instead of {slab}% slab tax on FD interest.",
        ),
        (
            "Direct Plan Consolidation",
            f"Switch Regular MFs systematically up to your Rs. {ltcg:,.0f}/yr LTCG exempt ceiling + any realized short/long-term losses to stop recurring ~0.9% annual trail commissions.",
        ),
    ]
    if has_children:
        rules.extend([
            (
                "Minor Clubbing Rule (Sec 64(1A))",
                "Realized income from minor accounts clubs with the higher-earning parent (the New Tax Regime removes the Rs. 1,500/child exemption). Avoid FDs and IDCW/dividend plans in minor names.",
            ),
            (
                "Growth MFs → Redeem After Age 18",
                f"Use Growth-option Equity/Aggressive Hybrid MFs in minor folios and redeem after age 18. Post-18 gains are taxed in the child's own PAN (own Rs. {ltcg:,.0f}/yr LTCG exemption + basic slab).",
            ),
            (
                "EEE Debt Shield (PPF / SSY)",
                "Interest and maturity are 100% tax-free (Sec 10(11)/10(11A)) with zero parent clubbing — ideal for the Debt leg of children's education goals.",
            ),
        ])
    if has_spouse:
        spouse_lbl = "Wife" if has_wife_word else "Spouse"
        rules.append((
            "Spousal Transfer Guard (Sec 64(1))",
            f"{spouse_lbl} PAN's separate Rs. {ltcg:,.0f}/yr LTCG exemption applies cleanly to investments from her/their own earned income/corpus; direct cash gifts from Self PAN club primary returns back to Self PAN.",
        ))

    if has_spouse and has_children:
        heading = "Tax-Saving Playbook for Wife PAN & Kids' Education Accounts" if has_wife_word else "Tax-Saving Playbook (Spouse PAN & Children Accounts)"
    elif has_spouse:
        heading = "Tax-Saving Playbook (Self & Spouse PAN)"
    elif has_children:
        heading = "Tax-Saving Playbook (Self PAN & Children Accounts)"
    else:
        heading = "Tax-Saving Playbook (Direct MFs & Arbitrage)"
    return heading, rules


def _build_sip_deployment_plan(
    allocations_raw: list[dict],
    consolidated_mfs: list[dict],
    holdings: pd.DataFrame,
    ref_date: date,
    surplus: float,
    ledger_stats: dict | None = None,
    stocks_data: dict | None = None,
    etf_liquidity: dict[str, dict] | None = None,
    price_map: dict[str, float] | None = None,
    sell_proceeds_est: float = 0.0,
    opportunities: dict | None = None,
    profile: dict | None = None,
) -> tuple[list[dict], dict]:
    """Build concrete Goal SIP allocations, existing Stock/MF SIP audit, and current-price order schedule."""
    px_map: dict[str, float] = {str(k).upper(): float(v) for k, v in (price_map or {}).items() if v}
    liq_map = etf_liquidity or {}
    for sym_l, liq in liq_map.items():
        if liq and liq.get("ltp"):
            px_map.setdefault(str(sym_l).upper(), float(liq["ltp"]))
    if holdings is not None and not holdings.empty:
        for _, hr in holdings.iterrows():
            s_k = str(hr.get("symbol") or "").strip().upper()
            px_v = float(hr.get("current_price") or 0.0)
            if s_k and px_v > 0:
                px_map.setdefault(s_k, px_v)

    # 1. Select best existing Direct MFs & Core ETFs (excluding UNDERPERFORMER/STOP/Regular)
    dir_mfs = [m for m in consolidated_mfs if m.get("plan_type") == "Direct"]
    usable_eq_mfs = sorted(
        [
            m for m in dir_mfs
            if m.get("asset_class") in ("Equity MF", "Hybrid MF")
            and m.get("final_kind") in ("BUY", "HOLD")
            and "SMALL" not in m["name"].upper()
        ],
        key=lambda m: (0 if m.get("final_kind") == "BUY" else 1, -int(m.get("quant_score") or 0), -float(m.get("value") or 0)),
    )
    usable_multicap_mfs = [
        m for m in usable_eq_mfs
        if any(k in m["name"].upper() for k in ("MULTICAP", "MULTI CAP", "LARGE", "NIFTY", "FLEXI"))
    ] or usable_eq_mfs
    usable_debt_mfs = sorted(
        [
            m for m in dir_mfs
            if m.get("asset_class") == "Debt MF" and m.get("final_kind") in ("BUY", "HOLD")
        ],
        key=lambda m: (0 if m.get("final_kind") == "BUY" else 1, -int(m.get("quant_score") or 0)),
    )

    def _pick_mf(cands: list[dict], fallback_name: str, skip_name: str = "") -> dict:
        for m in cands:
            if m["name"] != skip_name:
                return {
                    "instrument": m["name"],
                    "kind": "Direct MF",
                    "broker": "Zerodha Coin",
                    "price_label": "NAV",
                    "price": round(float(m.get("cur_nav") or 0.0), 3),
                    "status_note": m.get("final_call") or "Direct Plan",
                }
        return {
            "instrument": fallback_name,
            "kind": "Direct MF",
            "broker": "Zerodha Coin",
            "price_label": "NAV",
            "price": 0.0,
            "status_note": "Recommended Direct Fund",
        }

    def _pick_etf(sym: str, fallback_ltp: float = 0.0, note: str = "Liquid Core ETF", fallback_mf: dict | None = None) -> dict:
        liq = liq_map.get(sym) or {}
        prem = liq.get("premium_pct")
        trd_cr = liq.get("turnover_cr")
        gate_fail = (prem is not None and float(prem) > 2.0) or (trd_cr is not None and float(trd_cr) < 1.5)
        if gate_fail and fallback_mf is not None:
            why = f"Prem {prem:+.1f}%" if (prem is not None and float(prem) > 2.0) else f"Thin turnover Rs. {float(trd_cr):.1f}Cr/d"
            return {
                **fallback_mf,
                "status_note": f"Tab 6 ETF Gate ({sym}: {why}) → Coin Direct MF",
                "gate_status": f"GATED ({sym}: {why})",
            }
        ltp = float(px_map.get(sym) or fallback_ltp or 0.0)
        inav = liq.get("inav")
        if liq and prem is not None and trd_cr is not None:
            gate_str = f"Tab 6 Verified (iNAV {float(prem):+.2f}% · Rs. {float(trd_cr):.1f}Cr/d)"
        elif liq and prem is not None:
            gate_str = f"Tab 6 iNAV {float(prem):+.2f}%"
        else:
            gate_str = "Limit near NSE iNAV"
        return {
            "instrument": sym,
            "kind": "Core ETF",
            "broker": "Zerodha Kite",
            "price_label": "LTP",
            "price": round(ltp, 2),
            "inav": round(float(inav), 2) if inav else None,
            "status_note": note,
            "gate_status": gate_str,
        }

    core_eq_1 = _pick_mf(usable_eq_mfs, "Parag Parikh Flexi Cap Fund - Direct Plan")
    core_eq_2 = _pick_mf(usable_multicap_mfs, "SBI Multicap Fund - Direct Plan", skip_name=core_eq_1["instrument"])
    debt_1 = _pick_mf(usable_debt_mfs, "HDFC Corporate Bond Fund - Direct Plan")
    nifty_etf = _pick_etf("NIFTYBEES", note="Nifty 50 Core ETF (Limit near iNAV)", fallback_mf=core_eq_1)
    mid_etf = _pick_etf("MID150BEES", note="Nifty Midcap 150 ETF (Limit near iNAV)", fallback_mf=core_eq_2)
    junior_etf = _pick_etf("JUNIORBEES", note="Nifty Next 50 ETF (Limit near iNAV)", fallback_mf=core_eq_1)
    liquid_etf = _pick_etf("LIQUIDCASE", note="Zerodha Nifty 1D Rate Liquid ETF", fallback_mf=debt_1)

    # 2. Compute concrete goal SIP legs with current-date NAV/LTP & monthly qty
    allocations: list[dict] = []
    agg_map: dict[tuple[str, str, str], dict] = {}
    for row in allocations_raw:
        g = row["goal"]
        yrs = float(row["yrs"])
        alloc_amt = float(row["alloc_sip"])
        req_amt = float(row["req_sip"])

        if yrs <= 2.0:
            weights = [(1.0, debt_1)]
        elif yrs <= 6.0:
            weights = [(0.65, core_eq_1), (0.35, debt_1)]
        elif yrs <= 9.0:
            second = core_eq_2 if core_eq_2["instrument"] != core_eq_1["instrument"] else nifty_etf
            weights = [(0.55, core_eq_1), (0.30, second), (0.15, debt_1)]
        else:
            eq2 = mid_etf if mid_etf["price"] > 0 else core_eq_2
            eq1 = nifty_etf if (nifty_etf["price"] > 0 and yrs >= 12.0) else core_eq_1
            if eq1["instrument"] == core_eq_1["instrument"]:
                weights = [(0.50, core_eq_1), (0.45, eq2), (0.05, debt_1)]
            else:
                weights = [(0.35, core_eq_1), (0.35, eq1), (0.25, eq2), (0.05, debt_1)]

        legs: list[dict] = []
        base_budget = alloc_amt if alloc_amt > 0 else req_amt
        rem_amt = base_budget
        for idx, (w_pct, inst) in enumerate(weights):
            amt = round(rem_amt, 0) if idx == len(weights) - 1 else round(base_budget * w_pct / 100.0) * 100.0
            rem_amt = max(0.0, rem_amt - amt)
            px = float(inst.get("price") or 0.0)
            if inst["kind"] == "Core ETF" and px > 0:
                est_qty = float(max(1, int(round(amt / px)))) if amt >= px * 0.5 else 0.0
                qty_unit = "sh/mo"
            elif px > 0:
                est_qty = round(amt / px, 2)
                qty_unit = "u/mo"
            else:
                est_qty = 0.0
                qty_unit = ""
            leg = {
                "instrument": inst["instrument"],
                "kind": inst["kind"],
                "broker": inst["broker"],
                "pct": int(round(w_pct * 100)),
                "amount": amt,
                "price_label": inst["price_label"],
                "price": px,
                "units_per_mo": est_qty,
                "qty_unit": qty_unit,
                "status_note": inst["status_note"],
            }
            legs.append(leg)
            if alloc_amt > 0 and amt > 0:
                akey = (inst["instrument"], inst["kind"], inst["broker"])
                if akey not in agg_map:
                    agg_map[akey] = {
                        "instrument": inst["instrument"],
                        "kind": inst["kind"],
                        "broker": inst["broker"],
                        "price_label": inst["price_label"],
                        "price": px,
                        "total_amt": 0.0,
                        "goals": [],
                    }
                agg_map[akey]["total_amt"] += amt
                agg_map[akey]["goals"].append(f"{g['label']} ({int(round(w_pct * 100))}%)")

        auto_pref = " + ".join(f"{l['instrument']} ({l['pct']}%)" for l in legs)
        user_pref = str(g.get("preferred_fund") or "").strip()
        allocations.append({
            "label": g["label"],
            "target_year": g.get("target_year"),
            "yrs": yrs,
            "status": row["status"],
            "alloc_sip": alloc_amt,
            "req_sip": req_amt,
            "mix_label": row["mix_label"],
            "preferred_fund": user_pref or auto_pref or row["mix_label"],
            "sip_legs": legs,
        })

    new_sip_schedule: list[dict] = []
    for item in agg_map.values():
        px = item["price"]
        amt = round(item["total_amt"], 0)
        if item["kind"] == "Core ETF" and px > 0:
            qty = float(max(0, int(amt // px)))
            actual_amt = round(qty * px, 2)
            qty_unit = "shares/mo"
        elif px > 0:
            actual_amt = amt
            qty = round(amt / px, 2)
            qty_unit = "units/mo"
        else:
            actual_amt = amt
            qty = 0.0
            qty_unit = ""
        new_sip_schedule.append({
            **item,
            "total_amt": amt,
            "actual_amt": actual_amt,
            "est_qty": qty,
            "qty_unit": qty_unit,
            "goals_str": " · ".join(item["goals"]),
        })
    new_sip_schedule.sort(key=lambda x: -x["actual_amt"])
    monthly_planned_rs = round(sum(x["actual_amt"] for x in new_sip_schedule), 2)
    monthly_remaining_rs = round(max(0.0, surplus - monthly_planned_rs), 2)

    # 2b. One-Time Buy Plan: Tab 6 Watchlist / Market-Scan Satellite Sleeve + Kids Horizon Lumpsums
    exit_proceeds = round(max(0.0, float(sell_proceeds_est or 0.0)), 0)
    is_sample_exit = exit_proceeds <= 0.0
    total_ot_budget = exit_proceeds if exit_proceeds > 0 else 100000.0

    inv_cfg = (profile or {}).get("investor") or {}
    cfg_sat_pct = max(0.0, min(40.0, float(inv_cfg.get("one_time_satellite_pct") or 0.0)))
    qual_stocks_src = [
        r for r in ((opportunities or {}).get("qualified_buy_stocks") or [])
        if str(r.get("opp_kind") or "") == "BUY" and float(r.get("cmp") or 0.0) > 0
    ]

    sat_items: list[dict] = []
    sat_budget = round(total_ot_budget * cfg_sat_pct / 100.0, 0) if (cfg_sat_pct > 0 and qual_stocks_src) else 0.0
    sat_rem = sat_budget
    if sat_budget > 0 and qual_stocks_src:
        pick_pool = qual_stocks_src[:3]
        for s_idx, qst in enumerate(pick_pool):
            if sat_rem <= 0:
                break
            cmp_s = float(qst.get("cmp") or 0.0)
            cap_rm = float(qst.get("cap_room") or sat_rem)
            target_sl = sat_rem if s_idx == len(pick_pool) - 1 else round(sat_budget / len(pick_pool), 0)
            alloc_cap = min(sat_rem, cap_rm, target_sl)
            qty_s = int(alloc_cap // cmp_s) if cmp_s > 0 else 0
            if qty_s <= 0:
                continue
            cost_s = round(qty_s * cmp_s, 2)
            sat_rem = max(0.0, sat_rem - cost_s)
            sat_items.append({
                "symbol": qst["symbol"],
                "company_name": qst.get("company_name") or qst["symbol"],
                "source": qst.get("source") or "Watchlist",
                "score": int((qst.get("quant_eval") or {}).get("score") or 0),
                "opp_call": qst.get("opp_call") or "BUY / ACCUMULATE",
                "cap_room": round(cap_rm, 0),
                "price": round(cmp_s, 2),
                "est_qty": float(qty_s),
                "actual_cost": cost_s,
            })

    sat_spent = round(sum(float(x["actual_cost"]) for x in sat_items), 2)
    kids_budget = round(max(0.0, total_ot_budget - sat_spent), 2)
    ot_budget = kids_budget
    kids_rows = [
        r for r in allocations_raw
        if any(k in str(r["goal"].get("label") or "").lower() for k in ("child", "kid", "edu", "college", "daughter", "son"))
    ]
    target_rows_ot = kids_rows or allocations_raw
    ot_weights_raw: list[tuple[dict, float]] = []
    for r in target_rows_ot:
        g = r["goal"]
        corp = float(g.get("assigned_corpus") or 0.0)
        req_s = max(1000.0, float(r.get("req_sip") or 0.0))
        w = req_s * (1.6 if corp <= 0 else 0.75)
        ot_weights_raw.append((r, w))
    tot_w_ot = sum(w for _, w in ot_weights_raw) or 1.0

    ot_items: list[dict] = []
    ot_goal_boost: dict[str, float] = {}
    ot_spent = 0.0
    for g_idx, (r, w) in enumerate(ot_weights_raw):
        g = r["goal"]
        yrs_ot = float(r["yrs"])
        g_lbl = str(g.get("label") or "")
        is_last_g = g_idx == len(ot_weights_raw) - 1
        g_budget = max(0.0, ot_budget - ot_spent) if is_last_g else round(ot_budget * w / tot_w_ot, 0)

        if yrs_ot <= 6.0:
            liq_choice = liquid_etf if (liquid_etf["price"] > 0 or liquid_etf.get("kind") == "Direct MF") else debt_1
            ot_splits = [(0.60, liq_choice), (0.40, core_eq_1)]
        elif yrs_ot <= 9.0:
            eq_choice = nifty_etf if (nifty_etf["price"] > 0 or nifty_etf.get("kind") == "Direct MF") else core_eq_1
            ot_splits = [(0.60, eq_choice), (0.40, core_eq_1)]
        else:
            m_choice = mid_etf if (mid_etf["price"] > 0 or mid_etf.get("kind") == "Direct MF") else core_eq_2
            j_choice = junior_etf if (junior_etf["price"] > 0 or junior_etf.get("kind") == "Direct MF") else (nifty_etf if nifty_etf["price"] > 0 else core_eq_1)
            ot_splits = [(0.55, m_choice), (0.45, j_choice)]

        g_rem = g_budget
        for s_idx, (sp_pct, inst) in enumerate(ot_splits):
            is_last_leg = is_last_g and s_idx == len(ot_splits) - 1
            raw_leg_amt = max(0.0, ot_budget - ot_spent) if is_last_leg else (g_rem if s_idx == len(ot_splits) - 1 else round(g_budget * sp_pct, 0))
            px = float(inst.get("price") or 0.0)
            if inst["kind"] == "Core ETF" and px > 0:
                qty_ot = float(max(0, int(raw_leg_amt // px)))
                cost_ot = round(qty_ot * px, 2)
                qty_u = "shares"
            elif px > 0:
                cost_ot = round(raw_leg_amt, 0)
                qty_ot = round(cost_ot / px, 2)
                qty_u = "units"
            else:
                cost_ot = round(raw_leg_amt, 0)
                qty_ot = 0.0
                qty_u = ""
            if cost_ot <= 0 and not is_last_leg:
                continue
            ot_spent += cost_ot
            g_rem = max(0.0, g_rem - cost_ot)
            ot_goal_boost[g_lbl] = ot_goal_boost.get(g_lbl, 0.0) + cost_ot
            ot_items.append({
                "goal": g_lbl,
                "target_year": g.get("target_year"),
                "yrs": yrs_ot,
                "instrument": inst["instrument"],
                "kind": inst["kind"],
                "broker": inst["broker"],
                "pct": int(round(sp_pct * 100)),
                "price_label": inst["price_label"],
                "price": px,
                "est_qty": qty_ot,
                "qty_unit": qty_u,
                "actual_cost": cost_ot,
                "status_note": inst["status_note"],
                "gate_status": inst.get("gate_status") or "",
            })

    # If leftover > smallest Direct MF or Liquid ETF price, allocate tightly into Core MF/LIQUIDCASE so we sit near budget
    leftover_ot = round(max(0.0, ot_budget - ot_spent), 2)
    mf_ot_rows = [it for it in ot_items if it["kind"] == "Direct MF"]
    if leftover_ot >= 100.0 and mf_ot_rows:
        top_mf = mf_ot_rows[0]
        top_mf["actual_cost"] = round(top_mf["actual_cost"] + leftover_ot, 2)
        if top_mf["price"] > 0:
            top_mf["est_qty"] = round(top_mf["actual_cost"] / top_mf["price"], 2)
        ot_goal_boost[top_mf["goal"]] = ot_goal_boost.get(top_mf["goal"], 0.0) + leftover_ot
    elif liquid_etf["price"] > 0 and leftover_ot >= liquid_etf["price"]:
        add_sh = int(leftover_ot // liquid_etf["price"])
        if add_sh > 0:
            add_cost = round(add_sh * liquid_etf["price"], 2)
            liq_row = next((it for it in ot_items if it["instrument"] == "LIQUIDCASE"), None)
            if liq_row:
                liq_row["est_qty"] += add_sh
                liq_row["actual_cost"] = round(liq_row["actual_cost"] + add_cost, 2)
                ot_goal_boost[liq_row["goal"]] = ot_goal_boost.get(liq_row["goal"], 0.0) + add_cost

    kids_spent = round(sum(float(it["actual_cost"]) for it in ot_items), 2)
    total_ot_spent = round(kids_spent + sat_spent, 2)
    leftover_ot = round(max(0.0, total_ot_budget - total_ot_spent), 2)

    ot_goal_summary = []
    for r in target_rows_ot:
        g = r["goal"]
        lbl = str(g.get("label") or "")
        corp = float(g.get("assigned_corpus") or 0.0)
        boost = round(ot_goal_boost.get(lbl, 0.0), 0)
        alloc_mo = next((a["alloc_sip"] for a in allocations if a["label"] == lbl), 0.0)
        ot_goal_summary.append({
            "label": lbl,
            "target_year": g.get("target_year"),
            "yrs": r["yrs"],
            "existing_corpus": round(corp, 0),
            "one_time_boost": boost,
            "new_corpus": round(corp + boost, 0),
            "monthly_sip": round(alloc_mo, 0),
        })

    one_time_plan = {
        "sell_proceeds_est": round(exit_proceeds, 0),
        "planning_budget": round(total_ot_budget, 0),
        "is_sample_budget": is_sample_exit,
        "configured_satellite_pct": cfg_sat_pct,
        "satellite_pct": round(cfg_sat_pct if sat_items else 0.0, 1),
        "kids_budget_rs": round(kids_budget, 0),
        "kids_planned_rs": round(kids_spent, 2),
        "satellite_budget_rs": round(sat_budget, 0),
        "satellite_planned_rs": round(sat_spent, 2),
        "satellite_items": sat_items,
        "qualified_watchlist_count": len(qual_stocks_src),
        "planned_rs": round(total_ot_spent, 2),
        "remaining_rs": round(leftover_ot, 2),
        "items": ot_items,
        "goal_summary": ot_goal_summary,
    }

    # 3. Audit Existing Stock SIPs (from Ledger) & Existing MF SIPs
    per_sym_ledger = (ledger_stats or {}).get("per_symbol") or {}
    stock_row_map: dict[str, dict] = {}
    for grp_k in ("loss_tails", "micro_gains", "core_positions"):
        for r in ((stocks_data or {}).get(grp_k) or []):
            stock_row_map[str(r.get("symbol") or "").upper()] = r

    existing_stock_sips: list[dict] = []
    freed_stock_sip_amt = 0.0
    continue_stock_sip_amt = 0.0
    seen_stock_syms: set[str] = set()
    for sym_k, info in sorted(per_sym_ledger.items()):
        if not info.get("is_sip_active"):
            continue
        sym_u = str(sym_k).upper()
        seen_stock_syms.add(sym_u)
        sr = stock_row_map.get(sym_u) or {}
        ltp = float(sr.get("ltp") or px_map.get(sym_u) or 0.0)
        est_mo = float(info.get("monthly_sip_est") or 0.0)
        if est_mo <= 0 and ltp > 0 and info.get("last_buy_qty"):
            est_mo = round(ltp * float(info["last_buy_qty"]), 0)
        est_sh = max(1, int(round(est_mo / ltp))) if (est_mo > 0 and ltp > 0) else int(info.get("last_buy_qty") or 0)
        sip_kind = str(sr.get("sip_kind") or ("STOP" if str(sr.get("action_kind") or "") == "SELL" else "PAUSE"))
        sip_call = str(sr.get("sip_call") or f"SIP: {sip_kind}")
        sip_reason = str(sr.get("sip_reason") or "ICICI ledger monthly buy cadence.")
        if sip_kind == "CONTINUE":
            continue_stock_sip_amt += est_mo
        else:
            freed_stock_sip_amt += est_mo
        existing_stock_sips.append({
            "symbol": sym_u,
            "company_name": str(sr.get("company_name") or info.get("company_name") or sym_u),
            "broker": str(sr.get("b_short") or "Self (ICICI)"),
            "ltp": round(ltp, 2),
            "est_monthly_rs": round(est_mo, 0),
            "est_monthly_qty": est_sh,
            "buy_months_1y": int(info.get("buy_months_1y") or 0),
            "last_buy": str(info.get("last_buy") or ""),
            "sip_kind": sip_kind,
            "sip_call": sip_call,
            "sip_reason": sip_reason,
            "verdict": str((sr.get("signal") or {}).get("verdict") or sr.get("action_kind") or ""),
        })

    # Also include any non-ledger holdings explicitly marked CONTINUE SIP if held in ETF/Equity
    for sym_u, sr in stock_row_map.items():
        if sym_u in seen_stock_syms:
            continue
        if sr.get("sip_kind") == "CONTINUE" and float(sr.get("val") or 0.0) >= 25000:
            ltp = float(sr.get("ltp") or px_map.get(sym_u) or 0.0)
            existing_stock_sips.append({
                "symbol": sym_u,
                "company_name": str(sr.get("company_name") or sym_u),
                "broker": str(sr.get("b_short") or sr.get("broker") or ""),
                "ltp": round(ltp, 2),
                "est_monthly_rs": 0.0,
                "est_monthly_qty": max(1, int(round(5000.0 / ltp))) if ltp > 0 else 0,
                "buy_months_1y": 0,
                "last_buy": "-",
                "sip_kind": "CONTINUE",
                "sip_call": str(sr.get("sip_call") or "SIP: CONTINUE"),
                "sip_reason": str(sr.get("sip_reason") or "Core compounder/ETF eligible for continued SIP."),
                "verdict": str((sr.get("signal") or {}).get("verdict") or ""),
            })

    sip_rank = {"STOP": 0, "PAUSE": 1, "CONTINUE": 2}
    existing_stock_sips.sort(key=lambda x: (sip_rank.get(x["sip_kind"], 9), -x["est_monthly_rs"], x["symbol"]))

    existing_mf_sips: list[dict] = []
    for m in consolidated_mfs:
        fk = str(m.get("final_kind") or "HOLD")
        nav = float(m.get("cur_nav") or 0.0)
        if m.get("plan_type") == "Regular":
            mf_sip_kind = "STOP"
            mf_sip_call = "STOP REGULAR SIP → SWITCH DIRECT"
        elif fk == "BUY":
            mf_sip_kind = "CONTINUE"
            mf_sip_call = "CONTINUE / TOP-UP SIP"
        elif fk in ("SELL", "TRIM"):
            mf_sip_kind = "STOP"
            mf_sip_call = "STOP SIP → REPLACE DIRECT"
        else:
            mf_sip_kind = "HOLD"
            mf_sip_call = "HOLD UNITS · PREFER CORE DIRECT"
        existing_mf_sips.append({
            "name": m["name"],
            "broker": m["broker"],
            "b_short": m.get("b_short", ""),
            "plan_type": m["plan_type"],
            "cur_nav": round(nav, 3),
            "value": float(m.get("value") or 0.0),
            "sip_kind": mf_sip_kind,
            "sip_call": mf_sip_call,
            "varsity_call": m.get("varsity_call", ""),
            "reason": m.get("final_reason", ""),
        })

    sip_summary = {
        "ref_date": str(ref_date),
        "monthly_surplus": round(surplus, 0),
        "monthly_planned_rs": monthly_planned_rs,
        "monthly_remaining_rs": monthly_remaining_rs,
        "freed_stock_sip_amt": round(freed_stock_sip_amt, 0),
        "continue_stock_sip_amt": round(continue_stock_sip_amt, 0),
        "effective_budget": round(surplus + freed_stock_sip_amt, 0),
        "combined_budget_rs": round(surplus + total_ot_budget, 0),
        "combined_planned_rs": round(monthly_planned_rs + total_ot_spent, 2),
        "existing_stock_sips": existing_stock_sips,
        "existing_mf_sips": existing_mf_sips,
        "new_sip_schedule": new_sip_schedule,
        "one_time_plan": one_time_plan,
    }
    return allocations, sip_summary


def build_mutual_funds_data(
    holdings: pd.DataFrame,
    profile: dict,
    ref_date: date,
    mf_analytics: dict[str, dict] | None = None,
    ledger_stats: dict | None = None,
    etf_liquidity: dict[str, dict] | None = None,
    fds: pd.DataFrame | None = None,
    stocks_data: dict | None = None,
    price_map: dict[str, float] | None = None,
    sell_proceeds_est: float = 0.0,
    opportunities: dict | None = None,
) -> dict:
    """Compute structured Mutual Funds switch plan, SIP allocation, Varsity audit, and tax playbook."""
    mf_plan = plan_mf_switches(holdings, profile, ledger_stats=ledger_stats)
    inv = profile.get("investor", {})
    surplus = float(inv.get("monthly_surplus", 0))
    reg_items = mf_plan["loss_exits"] + mf_plan["equity_switches"] + mf_plan["debt_regular"]
    tot_reg_val = sum(x["value"] for x in reg_items)
    tot_trail = sum(x["annual_trail_fee"] for x in reg_items)
    tot_sw_val = sum(x["switch_value"] for x in mf_plan["equity_switches"])
    direct_mfs = sorted(mf_plan["direct_mfs"], key=lambda d: -d["value"])
    tot_dir_val = sum(x["value"] for x in direct_mfs)

    brokers_present = sorted(holdings["broker"].astype(str).unique()) if not holdings.empty else []
    tax_playbook_heading, tax_playbook = build_tax_playbook(profile)

    allocations_raw, total_req_sip, unallocated = _allocate_goal_sips(profile.get("goals", []), ref_date, surplus)

    varsity_rows: list[dict] = []
    if mf_analytics and not holdings.empty:
        mf_rows = holdings[holdings.apply(is_mutual_fund_row, axis=1)]
        for _, r in mf_rows.sort_values(["plan_type", "current_value"], ascending=[False, False]).iterrows():
            m = mf_analytics.get(str(r["name"]).strip().upper())
            if not m:
                continue
            pp = classify_mf_passive_profile(
                str(r["name"]),
                plan_type=str(r["plan_type"]),
                asset_class=str(r["asset_class"]),
                alpha_3y=m.get("alpha_3y"),
            )
            brk_v = str(r.get("broker") or ("Zerodha" if str(r.get("plan_type")) == "Direct" else "ICICI Direct"))
            varsity_rows.append({
                "name": str(r["name"]),
                "broker": brk_v,
                "b_short": short_bucket_label(brk_v, profile),
                "plan_type": str(r["plan_type"]),
                "isin": str(r.get("isin") or ""),
                "strategy_layer": pp["strategy_layer"],
                "is_passive": pp["is_passive"],
                "switch_target": pp["switch_target"],
                "roll_3y_med": m.get("roll_3y_med"),
                "roll_3y_min": m.get("roll_3y_min"),
                "roll_5y_med": m.get("roll_5y_med"),
                "std_dev_pct": m.get("std_dev_pct"),
                "sharpe": m.get("sharpe"),
                "sortino": m.get("sortino"),
                "up_capture": m.get("up_capture"),
                "down_capture": m.get("down_capture"),
                "alpha_3y": m.get("alpha_3y"),
                "tracking_diff_pct": m.get("tracking_diff_pct"),
                "tracking_error_pct": m.get("tracking_error_pct"),
                "verdict": m.get("verdict", "N/A"),
            })

    # Passive Core vs Active & ETF Liquidity Audit (Passive Guide Framework)
    passive_eq_val = 0.0
    active_eq_mf_val = 0.0
    thematic_val = 0.0
    gold_silver_val = 0.0
    etf_checks: list[dict] = []
    etf_liq_map = etf_liquidity or {}

    if not holdings.empty:
        mf_mask = holdings.apply(is_mutual_fund_row, axis=1)
        for _, r in holdings.iterrows():
            val = float(r.get("current_value") or 0.0)
            ac = str(r.get("asset_class") or "")
            is_mf = bool(is_mutual_fund_row(r))
            pp = classify_mf_passive_profile(str(r.get("name") or ""), plan_type=str(r.get("plan_type") or ""), asset_class=ac)
            if ac == "Gold & Silver":
                gold_silver_val += val
            elif ac == "Equity ETF / Index" or (is_mf and ac in ("Equity MF", "Hybrid MF") and pp["is_passive"]):
                passive_eq_val += val
            elif is_mf and ac in ("Equity MF", "Hybrid MF"):
                active_eq_mf_val += val
                if pp["is_thematic"]:
                    thematic_val += val

        etf_df = holdings[(~mf_mask) & (holdings["asset_class"].isin(["Equity ETF / Index", "Gold & Silver"]))].copy()
        if not etf_df.empty:
            if "broker" not in etf_df.columns:
                etf_df["broker"] = "Zerodha"
            for (sym_k, brk_k), grp in etf_df.groupby(["symbol", "broker"]):
                sym_u = str(sym_k).strip().upper()
                brk_u = str(brk_k or "Zerodha").strip()
                b_sym = str(grp["broker_symbol"].iloc[0] or sym_u).strip().upper() if "broker_symbol" in grp.columns else sym_u
                raw_nm = str(grp["name"].iloc[0] or "").strip() if "name" in grp.columns else ""
                val_tot = float(grp["current_value"].sum())
                qty_tot = float(grp["qty"].sum()) if "qty" in grp.columns else 0.0
                ltp = float(grp["current_price"].iloc[0] or 0.0)
                liq = etf_liq_map.get(sym_u) or {}
                etf_checks.append({
                    "symbol": sym_u,
                    "broker": brk_u,
                    "b_short": short_bucket_label(brk_u, profile),
                    "broker_symbol": b_sym,
                    "name": raw_nm,
                    "asset_class": str(grp["asset_class"].iloc[0]),
                    "qty": round(qty_tot, 2),
                    "val": round(val_tot, 0),
                    "ltp": liq.get("ltp") or round(ltp, 2),
                    "inav": liq.get("inav"),
                    "premium_pct": liq.get("premium_pct"),
                    "spread_pct": liq.get("spread_pct"),
                    "status": liq.get("status") or "Check live NSE iNAV & Bid-Ask Spread (use Limit order)",
                })
            etf_checks.sort(key=lambda x: -x["val"])

    eq_mf_etf_total = passive_eq_val + active_eq_mf_val
    passive_core_pct = round((passive_eq_val / eq_mf_etf_total) * 100.0, 1) if eq_mf_etf_total > 0 else 0.0
    switch_to_index_candidates = [
        x for x in (mf_plan["loss_exits"] + mf_plan["equity_switches"])
        if "Index" in x.get("switch_target", "") or "GOLDBEES" in x.get("switch_target", "")
    ]

    px_etf_lookup: dict[str, float] = {str(k).upper(): float(v) for k, v in (price_map or {}).items() if v}
    for ec in etf_checks:
        if ec.get("ltp"):
            px_etf_lookup.setdefault(ec["symbol"], float(ec["ltp"]))
        st_u = str(ec.get("status") or "").upper()
        if "THIN TURNOVER" in st_u:
            ec["execution_action"] = "HOLD EXISTING · BUY DIRECT INDEX MF INSTEAD"
        elif "WIDE" in st_u:
            ec["execution_action"] = "AVOID MARKET ORDER · SWITCH TO DIRECT MF"
        elif ec.get("inav"):
            ec["execution_action"] = f"KEEP LIQUID · BUY/ADD LIMIT NEAR Rs. {float(ec['inav']):,.2f}"
        else:
            ec["execution_action"] = "VERIFY LIVE iNAV ON NSE · LIMIT ORDER ONLY"

    upgrade_actions: list[dict] = []
    immediate_switch_rs = 0.0
    apr1_switch_rs = 0.0
    for x in switch_to_index_candidates:
        sw_u = float(x.get("switch_units") or 0.0)
        sw_v = float(x.get("switch_value") or 0.0)
        tot_v = float(x.get("value") or 0.0)
        sw_tgt = str(x.get("switch_target") or "")
        is_loss = float(x.get("pnl") or 0.0) < 0
        if "GOLDBEES" in sw_tgt:
            t_sym = "GOLDBEES"
            t_inst = "GOLDBEES (Gold ETF)"
            t_kind = "ETF"
        elif "500" in sw_tgt:
            t_sym = "NIFTYBEES"
            t_inst = "Direct Nifty 500 Index MF (or NIFTYBEES)"
            t_kind = "MF"
        else:
            t_sym = "NIFTYBEES"
            t_inst = "Direct Nifty 50 / 100 Index MF (or NIFTYBEES)"
            t_kind = "MF"
        t_px = float(px_etf_lookup.get(t_sym) or 0.0)
        exec_amt = sw_v if sw_u > 0 else tot_v
        est_qty = int(round(exec_amt / t_px)) if (t_px > 0 and exec_amt > 0) else 0
        if is_loss:
            timing = "STEP 1 · EXECUTE NOW (0 Tax Loss Offset)"
            immediate_switch_rs += sw_v
        elif sw_u > 0:
            timing = "STEP 2 · EXECUTE NOW (Within FY LTCG)"
            immediate_switch_rs += sw_v
        else:
            timing = "STEP 3 · QUEUE APR 1 (Stop SIP Now)"
            apr1_switch_rs += tot_v
        upgrade_actions.append({
            "name": x["name"],
            "broker": x.get("broker", "ICICI Direct"),
            "b_short": short_bucket_label(x.get("broker", "ICICI Direct"), profile),
            "total_val": round(tot_v, 0),
            "switch_units": sw_u,
            "switch_val": round(sw_v, 0),
            "timing": timing,
            "is_immediate": sw_u > 0 or is_loss,
            "target_instrument": t_inst,
            "target_symbol": t_sym,
            "target_kind": t_kind,
            "target_price": round(t_px, 2),
            "est_target_qty": est_qty,
            "reason": sw_tgt,
        })

    passive_audit = {
        "passive_eq_val": round(passive_eq_val, 0),
        "active_eq_mf_val": round(active_eq_mf_val, 0),
        "passive_core_pct": passive_core_pct,
        "thematic_val": round(thematic_val, 0),
        "gold_silver_val": round(gold_silver_val, 0),
        "etf_checks": etf_checks,
        "upgrade_actions": upgrade_actions,
        "immediate_switch_rs": round(immediate_switch_rs, 0),
        "apr1_switch_rs": round(apr1_switch_rs, 0),
        "switch_to_index_count": len(switch_to_index_candidates),
        "switch_to_index_names": [x["name"] for x in switch_to_index_candidates],
    }

    # Build Consolidated Quantitative Mutual Fund Table (resolves A1 / A2 / Varsity / Passive conflicts)
    varsity_by_name = {m["name"].strip().upper(): m for m in varsity_rows}
    tax_by_name: dict[str, dict] = {}
    for x in mf_plan["loss_exits"]:
        tax_by_name[str(x["name"]).strip().upper()] = {**x, "_tax_grp": "LOSS_EXIT"}
    for x in mf_plan["equity_switches"]:
        tax_by_name[str(x["name"]).strip().upper()] = {**x, "_tax_grp": "EQUITY_SWITCH"}
    for x in mf_plan["debt_regular"]:
        tax_by_name[str(x["name"]).strip().upper()] = {**x, "_tax_grp": "DEBT_REG"}

    consolidated_mfs: list[dict] = []
    if not holdings.empty:
        mf_df_all = holdings[holdings.apply(is_mutual_fund_row, axis=1)].copy()
        for _, r in mf_df_all.sort_values(["plan_type", "current_value"], ascending=[False, False]).iterrows():
            name = str(r["name"])
            n_key = name.strip().upper()
            plan_type = str(r.get("plan_type") or "Regular")
            asset_cls = str(r.get("asset_class") or "Equity MF")
            broker = str(r.get("broker") or ("Zerodha" if plan_type == "Direct" else "ICICI Direct"))
            units = float(r.get("qty") or 0.0)
            avg_nav = float(r.get("avg_price") or 0.0)
            cur_nav = float(r.get("current_price") or 0.0)
            val = float(r.get("current_value") or 0.0)
            pnl = float(r.get("unrealized_pnl") or 0.0)
            invested = float(r.get("invested_value") or max(0.0, val - pnl))
            pnl_pct = round((pnl / invested * 100.0), 1) if invested > 0 else 0.0

            vm = varsity_by_name.get(n_key) or {}
            tm = tax_by_name.get(n_key) or {}
            pp = classify_mf_passive_profile(name, plan_type=plan_type, asset_class=asset_cls, alpha_3y=vm.get("alpha_3y"))

            # Study 1: Tax / Switch Study
            sw_units = float(tm.get("switch_units") or 0.0)
            sw_val = float(tm.get("switch_value") or 0.0)
            tax_grp = tm.get("_tax_grp", "")
            if tax_grp == "LOSS_EXIT":
                tax_study_call = f"SELL ALL {units:,.1f}u (0 Tax Loss Offset)"
            elif tax_grp == "EQUITY_SWITCH":
                if sw_units > 0 and tm.get("status") == "FULL SWITCH NOW":
                    tax_study_call = f"FULL SWITCH {sw_units:,.1f}u (Tax-Free LTCG)"
                elif sw_units > 0:
                    tax_study_call = f"PART SWITCH {sw_units:,.1f}u (Use LTCG Room)"
                else:
                    tax_study_call = "DEFER SWITCH TO NEXT FY (LTCG Full)"
            elif tax_grp == "DEBT_REG":
                tax_study_call = f"SLAB-TAXED ({int(inv.get('tax_slab_pct', 30))}%) ON EXIT"
            else:
                tax_study_call = "DIRECT PLAN (0% Trail Fee)"

            # Study 2: Varsity Study
            v_verdict = str(vm.get("verdict") or "N/A (Refresh MFs)")
            sh = vm.get("sharpe")
            so = vm.get("sortino")
            dc = vm.get("down_capture")
            r3 = vm.get("roll_3y_med")

            # Quantitative 0-100 MF Score
            q_pts = 0
            q_avail = 0
            if sh is not None:
                q_avail += 15
                q_pts += 15 if sh >= 0.8 else (10 if sh >= 0.5 else (5 if sh >= 0.3 else 0))
            if so is not None:
                q_avail += 15
                q_pts += 15 if so >= 1.1 else (10 if so >= 0.7 else (4 if so >= 0.4 else 0))
            if dc is not None:
                q_avail += 10
                q_pts += 10 if dc <= 90 else (6 if dc <= 102 else 2)
            if r3 is not None:
                q_avail += 10
                q_pts += 10 if r3 >= 14 else (7 if r3 >= 11 else (3 if r3 >= 7 else 0))
            # Cost & Structure (30)
            q_avail += 30
            if plan_type == "Direct":
                q_pts += 30
            elif tax_grp == "LOSS_EXIT" or sw_units > 0:
                q_pts += 12
            else:
                q_pts += 6
            # Strategy / Passive Fit (20)
            q_avail += 20
            if pp["is_passive"] and plan_type == "Direct":
                q_pts += 20
            elif pp["is_thematic"]:
                q_pts += 8
            elif pp["is_large_cap"] and plan_type == "Regular":
                q_pts += 6
            else:
                q_pts += 16
            mf_score = int(round((q_pts / q_avail) * 100.0)) if q_avail > 0 else 50

            # Single Consolidated Action (reconciles A1 + A2 + Varsity + Passive)
            is_under = "UNDERPERFORMER" in v_verdict or "LAGGARD" in v_verdict
            if plan_type == "Regular" and tax_grp == "LOSS_EXIT":
                final_kind = "SELL"
                final_call = f"SELL REGULAR ALL → {pp['switch_target'].split('—')[0].strip()}"
                final_reason = "Loss exit creates 0-tax loss offset & stops 0.9%/yr Regular commission + FoF drag."
            elif plan_type == "Regular" and sw_units > 0:
                if tm.get("status") == "FULL SWITCH NOW":
                    final_kind = "SELL"
                    final_call = f"SWITCH ALL {sw_units:,.1f}u → DIRECT"
                else:
                    final_kind = "TRIM"
                    final_call = f"PART-SWITCH {sw_units:,.1f}u → DIRECT"
                final_reason = f"Resolves Varsity ({v_verdict}) vs Tax Study: switch {sw_units:,.1f}u tax-free now into {pp['switch_target']}."
            elif plan_type == "Regular" and tax_grp == "DEBT_REG":
                final_kind = "HOLD"
                final_call = "HOLD DEBT REGULAR (Check Arbitrage Shift)"
                final_reason = f"Slab-taxed ({int(inv.get('tax_slab_pct', 30))}%) on redemption; keep unless moving emergency/tax-free."
            elif plan_type == "Regular":
                if is_under or pp["is_thematic"] or pp["is_large_cap"]:
                    final_kind = "TRIM"
                    final_call = "STOP SIP · SWITCH IN APR 1 LTCG"
                    final_reason = f"Varsity/Passive flags fee or theme risk, but LTCG budget is full — stop SIPs now & switch tax-free next FY to {pp['switch_target']}."
                else:
                    final_kind = "HOLD"
                    final_call = "HOLD THIS FY · SWITCH NEXT FY"
                    final_reason = f"Varsity is {v_verdict}; LTCG room is full this FY — retain until Apr 1 reset, then switch tax-free to Direct."
            else:
                # Direct plan
                if is_under:
                    final_kind = "TRIM"
                    final_call = "STOP SIP / TRIM → REPLACE DIRECT"
                    final_reason = f"Varsity flags {v_verdict} (Sharpe {sh if sh is not None else '-'}, DownCap {dc if dc is not None else '-'}%). Redirect future SIPs to Outperformer / Nifty 500 Direct."
                elif pp["is_large_cap"] and vm.get("alpha_3y") is not None and vm["alpha_3y"] < 0:
                    final_kind = "HOLD"
                    final_call = "HOLD UNITS · SHIFT NEW SIP TO INDEX"
                    final_reason = f"Zero trail cost on existing units, but 3Y alpha ({vm['alpha_3y']:+.1f}%) trails Nifty 50 — route new SIPs to Nifty 50 Direct."
                elif "OUTPERFORMER" in v_verdict or "STEADY" in v_verdict or pp["is_passive"] or mf_score >= 78:
                    final_kind = "BUY"
                    final_call = "BUY / CONTINUE SIP (DIRECT)"
                    final_reason = f"Zero trail commission + strong risk-adjusted/passive score ({mf_score}/100)."
                else:
                    final_kind = "HOLD"
                    final_call = "HOLD DIRECT (IN-LINE)"
                    final_reason = f"Zero trail cost & {v_verdict} metrics ({mf_score}/100)."

            consolidated_mfs.append({
                "name": name,
                "broker": broker,
                "b_short": short_bucket_label(broker, profile),
                "broker_group": ("Zerodha" if "zerodha" in broker.lower() else ("ICICI Direct" if "icici" in broker.lower() else broker)),
                "plan_type": plan_type,
                "asset_class": asset_cls,
                "units": units,
                "avg_nav": round(avg_nav, 3),
                "cur_nav": round(cur_nav, 3),
                "invested": round(invested, 0),
                "value": round(val, 0),
                "pnl": round(pnl, 0),
                "pnl_pct": pnl_pct,
                "annual_trail_fee": round(val * 0.009, 0) if plan_type == "Regular" else 0.0,
                "switch_units": sw_units,
                "switch_value": round(sw_val, 0),
                "tax_study_call": tax_study_call,
                "varsity_call": v_verdict,
                "varsity_metrics": vm,
                "strategy_layer": pp["strategy_layer"],
                "passive_call": pp["switch_target"],
                "quant_score": mf_score,
                "final_kind": final_kind,
                "final_call": final_call,
                "final_reason": final_reason,
            })

    mf_kind_rank = {"SELL": 0, "TRIM": 1, "BUY": 2, "HOLD": 3}
    consolidated_mfs.sort(key=lambda x: (mf_kind_rank.get(x["final_kind"], 9), -x["value"]))
    mf_action_counts = {
        "BUY": sum(1 for x in consolidated_mfs if x["final_kind"] == "BUY"),
        "SELL": sum(1 for x in consolidated_mfs if x["final_kind"] == "SELL"),
        "TRIM": sum(1 for x in consolidated_mfs if x["final_kind"] == "TRIM"),
        "HOLD": sum(1 for x in consolidated_mfs if x["final_kind"] == "HOLD"),
    }

    inv_tmp = profile.get("investor", {})
    sp_tmp = profile.get("spouse", {})
    fd_tot_tmp = float(fds["principal"].sum()) if fds is not None and not fds.empty else 0.0
    cash_tot_tmp = float(inv_tmp.get("liquid_cash_and_savings", 0) or 0) + float(sp_tmp.get("liquid_cash_and_savings", 0) or 0) + fd_tot_tmp
    fd_vs_mf = analyze_fd_vs_mf(
        fds,
        profile,
        ref_date,
        cash_total=cash_tot_tmp,
        emergency_min=float(inv_tmp.get("min_emergency_buffer", 1000000) or 0),
    )

    allocations, sip_plan = _build_sip_deployment_plan(
        allocations_raw=allocations_raw,
        consolidated_mfs=consolidated_mfs,
        holdings=holdings,
        ref_date=ref_date,
        surplus=surplus,
        ledger_stats=ledger_stats,
        stocks_data=stocks_data,
        etf_liquidity=etf_liquidity,
        price_map=price_map,
        sell_proceeds_est=sell_proceeds_est,
        opportunities=opportunities,
        profile=profile,
    )

    return {
        "ref_date": str(ref_date),
        "surplus": surplus,
        "tax_slab_pct": inv.get("tax_slab_pct", 30),
        "reg_count": len(reg_items),
        "tot_reg_val": tot_reg_val,
        "tot_trail": tot_trail,
        "tot_sw_val": tot_sw_val,
        "tot_dir_val": tot_dir_val,
        "loss_exits": mf_plan["loss_exits"],
        "equity_switches": mf_plan["equity_switches"],
        "debt_regular": mf_plan["debt_regular"],
        "direct_mfs": direct_mfs,
        "ltcg_limit": mf_plan["ltcg_limit"],
        "ltcg_used": mf_plan["ltcg_used"],
        "deferred_equity_val": mf_plan["deferred_equity_val"],
        "loss_offset_created": mf_plan["loss_offset_created"],
        "ledger_fy_ltcg": mf_plan.get("ledger_fy_ltcg", 0.0),
        "ledger_fy_stcg": mf_plan.get("ledger_fy_stcg", 0.0),
        "fy_label": mf_plan.get("fy_label", ""),
        "allocations": allocations,
        "sip_plan": sip_plan,
        "total_req_sip": total_req_sip,
        "unallocated": unallocated,
        "varsity_rows": varsity_rows,
        "passive_audit": passive_audit,
        "consolidated_mfs": consolidated_mfs,
        "mf_action_counts": mf_action_counts,
        "fd_vs_mf": fd_vs_mf,
        "tax_buckets_banner": _format_tax_buckets_banner(brokers_present, profile),
        "tax_playbook_heading": tax_playbook_heading,
        "tax_playbook": tax_playbook,
    }


def build_mutual_funds_report(
    holdings: pd.DataFrame,
    profile: dict,
    ref_date: date,
    mf_analytics: dict[str, dict] | None = None,
    ledger_stats: dict | None = None,
) -> str:
    """Build a Markdown Mutual Funds report with exact switch units and tax-saving guidance."""
    data = build_mutual_funds_data(
        holdings, profile, ref_date, mf_analytics=mf_analytics, ledger_stats=ledger_stats
    )
    surplus = data["surplus"]

    lines: list[str] = [
        f"# Mutual Funds Action Report ({ref_date})",
        "",
        data["tax_buckets_banner"],
        "",
        f"## A. Regular MFs — Switch to Direct ({data['reg_count']} Funds | Total: Rs. {data['tot_reg_val']:,.0f} | Trail Fee: ~Rs. {data['tot_trail']:,.0f}/yr)",
        "",
        "### 1. Immediate Loss-Making Switch (0 Tax + Creates Loss Offset)",
        "",
    ]

    if data["loss_exits"]:
        lines.extend([
            "| Scheme | Units | Cur NAV | Value (Rs.) | Loss (Rs.) | Switch Units | Annual Fee Saved |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for x in data["loss_exits"]:
            lines.append(
                f"| {_md_cell(x['name'])} | {x['units']:,.3f} | {x['cur_nav']:.3f} | "
                f"{x['value']:,.0f} | {x['pnl']:+,.0f} | **{x['switch_units']:,.3f} (ALL)** | ~Rs. {x['annual_trail_fee']:,.0f}/yr |"
            )
    else:
        lines.append("No loss-making Regular MFs found.")

    lines.extend([
        "",
        f"### 2. Equity / Hybrid Regular → Direct Tax-Free Switch Plan (Budget: Rs. {data['ltcg_limit']:,.0f} LTCG/yr | FIFO > 12-mo units only)",
        "",
        "| Scheme | Total Units | Value (Rs.) | Total P&L (Rs.) | Switch Units | Switch Amt (Rs.) | Est. LTCG (Rs.) | Status |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
    ])
    for x in data["equity_switches"]:
        lines.append(
            f"| {_md_cell(x['name'])} | {x['units']:,.3f} | {x['value']:,.0f} | {x['pnl']:+,.0f} | "
            f"**{x['switch_units']:,.3f}** | {x['switch_value']:,.0f} | {x['est_gain']:,.0f} | `{x['status']}` |"
        )
    lines.extend([
        "",
        f"- **This FY Switch Total:** Rs. {data['tot_sw_val']:,.0f} moved to Direct (`LTCG used: Rs. {data['ltcg_used']:,.0f}`) | **Deferred for FY 2027-28:** Rs. {data['deferred_equity_val']:,.0f}",
    ])
    if data["loss_offset_created"] > 0:
        lines.append(
            f"- **Bonus Tax Room:** Exiting the loss FOF + weak Self tail stocks adds **Rs. {data['loss_offset_created']:,.0f}+** in Self PAN loss offset if you want to switch additional Regular units this FY."
        )

    lines.extend([
        "",
        "### 3. Debt Regular MFs (Slab-Taxed — Not Eligible for Rs. 1.25L Equity LTCG Exemption)",
        "",
    ])
    if data["debt_regular"]:
        lines.extend([
            "| Scheme | Units | Value (Rs.) | Unrealized Gain (Rs.) | Tax Treatment |",
            "| :--- | ---: | ---: | ---: | :--- |",
        ])
        for x in data["debt_regular"]:
            lines.append(
                f"| {_md_cell(x['name'])} | {x['units']:,.3f} | {x['value']:,.0f} | {x['pnl']:+,.0f} | "
                f"Taxed at {data['tax_slab_pct']}% slab on redemption; hold unless shifting to Arbitrage/Emergency |"
            )
    else:
        lines.append("None.")

    direct_mfs = data["direct_mfs"]
    lines.extend([
        "",
        f"## B. Direct Plan MFs ({len(direct_mfs)} Funds | Total: Rs. {data['tot_dir_val']:,.0f})",
        "",
        "| Scheme | Asset Class | Units | Value (Rs.) | Unrealized P&L (Rs.) |",
        "| :--- | :--- | ---: | ---: | ---: |",
    ])
    for x in direct_mfs:
        lines.append(
            f"| {_md_cell(x['name'])} | {x['asset_class']} | {x['units']:,.3f} | {x['value']:,.0f} | {x['pnl']:+,.0f} |"
        )

    lines.extend([
        "",
        f"## C. Monthly SIP Allocation Schedule (Budget: Rs. {surplus:,.0f}/month → Direct MFs)",
        "",
    ])
    if data["total_req_sip"] > surplus:
        lines.append(
            f"> **Funding Gap:** Rs. {data['total_req_sip']:,.0f}/mo required vs. Rs. {surplus:,.0f}/mo budget (prioritized by goal rank)."
        )
        lines.append("")
    lines.extend([
        "| Goal | Status | Suggested SIP | Required SIP | Target Fund / Mix |",
        "| :--- | :--- | ---: | ---: | :--- |",
    ])
    for row in data["allocations"]:
        lines.append(
            f"| {_md_cell(row['label'])} | {row['status']} | **Rs. {row['alloc_sip']:,.0f}/mo** | "
            f"Rs. {row['req_sip']:,.0f}/mo | {_md_cell(row['preferred_fund'])} |"
        )

    lines.extend(["", f"## D. {data['tax_playbook_heading']}", ""])
    for idx, (title, desc) in enumerate(data["tax_playbook"], start=1):
        lines.append(f"{idx}. **{title}:** {desc}")

    if data["varsity_rows"]:
        lines.extend([
            "",
            "## E. Varsity Fund Quality Audit (3Y/5Y Rolling · Sharpe · Sortino · Capture vs. Nifty 50)",
            "",
            "> Evaluated using Zerodha Varsity Module 11 (`rf = 6.5%`, `120716` UTI Nifty 50 Direct benchmark): prefer **OUTPERFORMER** funds with strong Sortino (`>= 1.0`), `Down Capture <= 95%`, and steady 3Y/5Y rolling CAGR.",
            "",
            "| Scheme | Plan | 3Y Roll Med (Min) | 5Y Roll Med | SD % | Sharpe | Sortino | Up / Down Cap | Varsity Verdict |",
            "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |",
        ])
        for m in data["varsity_rows"]:
            r3_med = f"{m['roll_3y_med']:.1f}%" if m.get("roll_3y_med") is not None else "N/A"
            r3_min = f"({m['roll_3y_min']:.1f}%)" if m.get("roll_3y_min") is not None else ""
            r5_med = f"{m['roll_5y_med']:.1f}%" if m.get("roll_5y_med") is not None else "N/A"
            sd = f"{m['std_dev_pct']:.1f}%" if m.get("std_dev_pct") is not None else "N/A"
            sh = f"{m['sharpe']:.2f}" if m.get("sharpe") is not None else "N/A"
            so = f"{m['sortino']:.2f}" if m.get("sortino") is not None else "N/A"
            if m.get("up_capture") is not None and m.get("down_capture") is not None:
                cap = f"{m['up_capture']:.0f}% / {m['down_capture']:.0f}%"
            else:
                cap = "-"
            lines.append(
                f"| {_md_cell(m['name'])} | {m['plan_type']} | {r3_med} {r3_min} | {r5_med} | "
                f"{sd} | {sh} | {so} | {cap} | **{m['verdict']}** |"
            )

    return "\n".join(lines) + "\n"


def _summarize_other_investments_df(other_investments: pd.DataFrame | None) -> dict:
    """Bucket non-broker CSV investments (EPF/PPF/NPS/SSY/Gold/Bonds/Real Estate) safely."""
    res = {
        "govt": 0.0,
        "re_home": 0.0,
        "re_invest": 0.0,
        "gold": 0.0,
        "bonds_other": 0.0,
        "rows": [],
    }
    if other_investments is None or other_investments.empty:
        return res
    for _, r in other_investments.iterrows():
        cat = str(r.get("category", "")).strip()
        cu = cat.upper()
        val = float(r.get("current_value", 0.0) or 0.0)
        if any(k in cu for k in ("EPF", "PPF", "NPS", "SSY")):
            res["govt"] += val
        elif "HOME" in cu or "SELF OCCUPIED" in cu or "SELF-OCCUPIED" in cu:
            res["re_home"] += val
        elif "REAL ESTATE" in cu or "LAND" in cu or "PLOT" in cu or "PROPERTY" in cu:
            res["re_invest"] += val
        elif "SGB" in cu or "GOLD" in cu or "SILVER" in cu:
            res["gold"] += val
        else:
            res["bonds_other"] += val
        res["rows"].append({
            "investment_id": str(r.get("investment_id", "")),
            "holder": str(r.get("holder", "Self")),
            "category": cat,
            "name": str(r.get("name", cat)),
            "invested_amount": float(r.get("invested_amount", 0.0) or 0.0),
            "current_value": val,
            "annual_contrib": float(r.get("annual_contrib", 0.0) or 0.0),
            "monthly_contrib": float(r.get("monthly_contrib", 0.0) or 0.0),
            "interest_rate": float(r.get("interest_rate", 0.0) or 0.0),
            "maturity_date": str(r.get("maturity_date", "")),
            "notes": str(r.get("notes", "")),
        })
    return res


def build_summary_data(
    holdings: pd.DataFrame,
    fds: pd.DataFrame,
    profile: dict,
    other_assets: dict,
    ref_date: date,
    cadence: str = "all",
    fundamentals: dict[str, dict] | None = None,
    ledger_stats: dict | None = None,
    other_investments: pd.DataFrame | None = None,
) -> dict:
    """Compute structured portfolio summary, alerts, hygiene counts, and goal SIP data."""
    inv = profile.get("investor", {})
    age = compute_age(inv.get("dob", "1980-01-01"), ref_date)
    ret_age = inv.get("retirement_age", 60)
    years_to_retire = max(0.0, ret_age - age)
    surplus = float(inv.get("monthly_surplus", 0))
    emergency_min = float(inv.get("min_emergency_buffer", 1000000))
    ltcg_limit = float(inv.get("annual_ltcg_exempt_limit", 125000))
    slab_pct = float(inv.get("tax_slab_pct", 30))

    broker_val = float(holdings["current_value"].sum()) if not holdings.empty else 0.0
    broker_inv = float(holdings["invested_value"].sum()) if not holdings.empty else 0.0
    broker_pnl = float(holdings["unrealized_pnl"].sum()) if not holdings.empty else 0.0
    fd_total = float(fds["principal"].sum()) if not fds.empty else 0.0
    spouse = profile.get("spouse", {})
    cash_total = (
        float(inv.get("liquid_cash_and_savings", 0))
        + float(spouse.get("liquid_cash_and_savings", 0))
        + fd_total
    )

    oi_sum = _summarize_other_investments_df(other_investments)
    govt = other_assets.get("fixed_income_govt", {})
    govt_total = sum(
        float(govt.get(k, 0))
        for k in ["epf_balance", "ppf_balance", "nps_balance", "ssy_balance"]
    ) + oi_sum["govt"]

    re_list = other_assets.get("real_estate_and_land", [])
    re_invest_val = sum(float(x.get("current_est_value", 0)) for x in re_list if x.get("type") != "self_occupied") + oi_sum["re_invest"]
    re_home_val = sum(float(x.get("current_est_value", 0)) for x in re_list if x.get("type") == "self_occupied") + oi_sum["re_home"]
    total_re_val = re_invest_val + re_home_val

    liabilities = profile.get("liabilities", [])
    total_debt = sum(float(l.get("outstanding_principal", 0)) for l in liabilities)

    investable_net_worth = (
        broker_val + cash_total + govt_total + re_invest_val + oi_sum["gold"] + oi_sum["bonds_other"]
    )
    total_net_worth = investable_net_worth + re_home_val - total_debt

    broker_breakdown: list[dict] = []
    if not holdings.empty:
        for brk, grp in holdings.groupby("broker"):
            broker_breakdown.append({
                "broker": str(brk),
                "val": float(grp["current_value"].sum()),
                "inv": float(grp["invested_value"].sum()),
                "pnl": float(grp["unrealized_pnl"].sum()),
                "positions": int(len(grp)),
                "tax_bucket": get_tax_bucket(str(brk), profile),
            })

    by_class = holdings.groupby("asset_class")["current_value"].sum().to_dict() if not holdings.empty else {}
    by_class["Fixed Deposits & Cash"] = cash_total
    if govt_total > 0:
        by_class["EPF / PPF / NPS"] = govt_total
    if oi_sum["gold"] > 0:
        by_class["Gold & Silver"] = by_class.get("Gold & Silver", 0.0) + oi_sum["gold"]
    if oi_sum["bonds_other"] > 0:
        by_class["Bonds & Other Fixed Income"] = oi_sum["bonds_other"]
    if re_invest_val > 0:
        by_class["Investment Land / Property"] = re_invest_val

    asset_allocation = [
        {
            "bucket": k,
            "val": float(v),
            "pct": (float(v) / investable_net_worth * 100.0) if investable_net_worth else 0.0,
        }
        for k, v in sorted(by_class.items(), key=lambda x: -x[1])
    ]

    lead_yrs = inv.get("glide_path_lead_years", 5)
    if years_to_retire > lead_yrs:
        target_eq_pct = min(80.0, max(35.0, 100.0 - age))
    else:
        pre_glide_eq = min(80.0, max(35.0, 100.0 - (ret_age - lead_yrs)))
        target_eq_pct = max(35.0, pre_glide_eq - (lead_yrs - years_to_retire) * 5.0)

    actual_eq_val = (
        by_class.get("Direct Equity", 0.0)
        + by_class.get("Equity MF", 0.0)
        + by_class.get("Equity ETF / Index", 0.0)
        + 0.70 * by_class.get("Hybrid MF", 0.0)
    )
    actual_eq_pct = (actual_eq_val / investable_net_worth * 100.0) if investable_net_worth > 0 else 0.0

    val_basis = "Broker Export"
    if not holdings.empty and "price_source" in holdings.columns:
        live_count = int(holdings["price_source"].astype(str).str.startswith(("live:", "cache:")).sum())
        if live_count > 0:
            val_basis = f"Market Refresh ({live_count}/{len(holdings)} live/cached, {len(holdings) - live_count} export fallback)"

    upcoming_24m = _upcoming_purchases(other_assets, ref_date, horizon_months=24.0)
    purchases_24m_total = sum(float(p.get("estimated_cost", 0)) for p, _, _ in upcoming_24m)

    raw_alerts: list[str] = []
    spouse_slab = float(spouse.get("tax_slab_pct", 0))
    raw_alerts.extend(
        _build_fd_maturity_alerts(
            fds, ref_date, slab_pct, cash_total, emergency_min, liabilities, spouse_slab_pct=spouse_slab
        )
    )
    raw_alerts.extend(_build_idle_liquidity_alerts(cash_total, emergency_min, purchases_24m_total, liabilities))
    if not holdings.empty:
        reg_mfs = holdings[holdings["plan_type"] == "Regular"]
        if not reg_mfs.empty:
            reg_val = reg_mfs["current_value"].sum()
            raw_alerts.append(
                f"  * [REGULAR MF COMMISSION DRAG] Rs. {reg_val:,.0f} sits in {len(reg_mfs)} Regular MFs "
                f"(~Rs. {reg_val * 0.009:,.0f}/yr trail fee) in Self PAN. See Mutual Funds report for exact switch units."
            )
    for p, t_date, mos_left in upcoming_24m:
        raw_alerts.append(
            f"  * [PURCHASE GLIDE ALERT - {mos_left:.1f} MOS] '{p['name']}' "
            f"(Rs. {p['estimated_cost']:,.0f} on {t_date}). Shift to Arbitrage/Liquid fund now."
        )
    if total_net_worth > 0 and (total_re_val / total_net_worth) > 0.60:
        raw_alerts.append(
            f"  * [ILLIQUIDITY CAP ALERT] Land/Real Estate is {total_re_val / total_net_worth * 100:.0f}% "
            f"of total net worth (> 60%)."
        )
    raw_alerts.extend(_build_rebalance_window_alerts(ref_date, profile, actual_eq_pct, target_eq_pct))
    raw_alerts.extend(_build_fy_start_alerts(ref_date, profile, other_assets, years_to_retire))
    if not raw_alerts:
        raw_alerts.append("  * All thresholds normal.")

    hygiene: dict | None = None
    if cadence in ("weekly", "all") and not holdings.empty:
        eq = holdings[~holdings.apply(is_mutual_fund_row, axis=1)].copy()
        cross_plans = plan_cross_account_exits(holdings, fundamentals, profile)
        dup_syms = {p["symbol"] for p in cross_plans}
        per_acct = eq.groupby(["symbol", "broker"]).agg(
            qty=("qty", "sum"),
            ltp=("current_price", "first"),
            val=("current_value", "sum"),
            pnl=("unrealized_pnl", "sum"),
            asset=("asset_class", "first"),
        ).reset_index()
        loss_tails, micro_gains = _classify_micro_stocks(
            per_acct[~per_acct["symbol"].isin(dup_syms)], fundamentals or {}, profile
        )
        weak_exits = [r for r in loss_tails if r["sell_qty"] == r["qty"]]
        part_trims = [r for r in loss_tails if 0 < r["sell_qty"] < r["qty"]]
        quality_holds = [r for r in loss_tails if r["sell_qty"] == 0]
        gain_prunes = [r for r in micro_gains if r["sell_qty"] > 0]
        hygiene = {
            "cross_count": len(cross_plans),
            "weak_exits": len(weak_exits),
            "part_trims": len(part_trims),
            "quality_holds": len(quality_holds),
            "gain_prunes": len(gain_prunes),
            "gain_keeps": len(micro_gains) - len(gain_prunes),
        }

    allocations: list[dict] = []
    total_req_sip = 0.0
    unallocated = 0.0
    if cadence in ("monthly", "all"):
        allocations_raw, total_req_sip, unallocated = _allocate_goal_sips(
            profile.get("goals", []), ref_date, surplus
        )
        allocations = [
            {
                "label": row["goal"]["label"],
                "target_year": row["goal"].get("target_year"),
                "yrs": row["yrs"],
                "status": row["status"],
                "alloc_sip": row["alloc_sip"],
                "req_sip": row["req_sip"],
                "mix_label": row["mix_label"],
                "preferred_fund": row["goal"].get("preferred_fund") or row["mix_label"],
            }
            for row in allocations_raw
        ]

    yearly_summary: dict | None = None
    if cadence in ("yearly", "all"):
        mf_plan = plan_mf_switches(holdings, profile, ledger_stats=ledger_stats)
        corp_nps = profile.get("corporate_nps", {})
        yearly_summary = {
            "loss_offset_created": mf_plan["loss_offset_created"],
            "ltcg_limit": mf_plan["ltcg_limit"],
            "annual_ltcg_limit": ltcg_limit,
            "glide_age": ret_age - lead_yrs,
            "glide_yrs_left": max(0.0, ret_age - lead_yrs - age),
            "corp_nps_enrolled": bool(corp_nps.get("enrolled", False)),
            "corp_nps_pct": corp_nps.get("max_deductible_pct_new_regime", 14),
            "years_to_retire": years_to_retire,
        }

    ledger_summary = None
    if ledger_stats and ledger_stats.get("available"):
        ledger_summary = {
            "fy_label": ledger_stats.get("fy_label", ""),
            **ledger_stats.get("summary", {}),
        }

    return {
        "ref_date": str(ref_date),
        "age": age,
        "ret_age": ret_age,
        "years_to_retire": years_to_retire,
        "val_basis": val_basis,
        "broker_val": broker_val,
        "broker_inv": broker_inv,
        "broker_pnl": broker_pnl,
        "broker_breakdown": broker_breakdown,
        "cash_total": cash_total,
        "fd_total": fd_total,
        "emergency_min": emergency_min,
        "govt_total": govt_total,
        "re_invest_val": re_invest_val,
        "re_home_val": re_home_val,
        "total_re_val": total_re_val,
        "total_debt": total_debt,
        "investable_net_worth": investable_net_worth,
        "total_net_worth": total_net_worth,
        "actual_eq_pct": actual_eq_pct,
        "target_eq_pct": target_eq_pct,
        "asset_allocation": asset_allocation,
        "alerts": [a.strip().lstrip("*").strip() for a in raw_alerts],
        "hygiene": hygiene,
        "surplus": surplus,
        "allocations": allocations,
        "total_req_sip": total_req_sip,
        "unallocated": unallocated,
        "yearly_summary": yearly_summary,
        "ledger_summary": ledger_summary,
        "other_investments_rows": oi_sum["rows"],
        "fd_vs_mf": analyze_fd_vs_mf(fds, profile, ref_date, cash_total=cash_total, emergency_min=emergency_min),
        "fds_rows": [
            {
                "fd_id": str(r.get("fd_id", "")),
                "holder": str(r.get("holder", "Self")),
                "bank": str(r.get("bank", "")),
                "principal": float(r.get("principal", 0.0) or 0.0),
                "interest_rate": float(r.get("interest_rate", 0.0) or 0.0),
                "maturity_date": r["maturity_date"].date().isoformat() if pd.notna(r["maturity_date"]) else "",
                "auto_renew": str(r.get("auto_renew", "")),
                "purpose": str(r.get("purpose", "")),
            }
            for _, r in fds.iterrows()
        ] if fds is not None and not fds.empty else [],
    }


def build_summary_report(
    holdings: pd.DataFrame,
    fds: pd.DataFrame,
    profile: dict,
    other_assets: dict,
    ref_date: date,
    cadence: str = "all",
    fundamentals: dict[str, dict] | None = None,
    stocks_filename: str = "",
    mf_filename: str = "",
    ledger_stats: dict | None = None,
    other_investments: pd.DataFrame | None = None,
) -> str:
    """Build a clean Markdown executive summary referencing the detailed Stocks & MF reports."""
    data = build_summary_data(
        holdings,
        fds,
        profile,
        other_assets,
        ref_date,
        cadence=cadence,
        fundamentals=fundamentals,
        ledger_stats=ledger_stats,
        other_investments=other_investments,
    )

    lines: list[str] = [
        f"# Portfolio & Goal Executive Summary ({ref_date})",
        "",
        f"**Investor Age:** {data['age']:.1f} yrs (Retire @ {data['ret_age']}) | **Valuation Basis:** {data['val_basis']}",
        "",
        "## 1. Consolidated Net Worth & Tax-Bucket Split",
        "",
        "| Category | Amount (Rs.) | Notes |",
        "| :--- | ---: | :--- |",
        f"| Broker Holdings (Total) | {data['broker_val']:,.0f} | Invested: Rs. {data['broker_inv']:,.0f} |",
    ]
    for b in data["broker_breakdown"]:
        lines.append(
            f"| &nbsp;&nbsp;↳ {b['broker']} | {b['val']:,.0f} | {b['tax_bucket']} ({b['positions']} positions) |"
        )
    lines.extend([
        f"| Bank Fixed Deposits & Cash | {data['cash_total']:,.0f} | Emergency buffer target: Rs. {data['emergency_min']:,.0f} |",
        f"| EPF / PPF / NPS | {data['govt_total']:,.0f} | Government fixed income |",
        f"| Real Estate (Invest + Home) | {data['total_re_val']:,.0f} | Invest: Rs. {data['re_invest_val']:,.0f} · Home: Rs. {data['re_home_val']:,.0f} |",
        f"| Outstanding Loans | -{data['total_debt']:,.0f} | Liabilities |",
        f"| **Investable Assets** | **{data['investable_net_worth']:,.0f}** | Financial + investment assets |",
        f"| **Total Net Worth** | **{data['total_net_worth']:,.0f}** | **Effective Equity: {data['actual_eq_pct']:.1f}%** (Age-{int(data['age'])} target: ~{data['target_eq_pct']:.0f}%) |",
        "",
        "### Asset Allocation",
        "",
        "| Bucket | Value (Rs.) | Share |",
        "| :--- | ---: | ---: |",
    ])
    for item in data["asset_allocation"]:
        lines.append(f"| {item['bucket']} | {item['val']:,.0f} | {item['pct']:.1f}% |")

    lines.extend(["", "## 2. When-Needed Smart Alerts & Triggers", ""])
    for a in data["alerts"]:
        lines.append(f"- {a}")

    if data["hygiene"] is not None:
        h = data["hygiene"]
        lines.extend([
            "",
            "## 3. Portfolio Hygiene Snapshot (Separate Self vs. Spouse PAN)",
            "",
            "| Hygiene Bucket | Count / Action Summary | Detail Report |",
            "| :--- | :--- | :--- |",
            f"| Cross-Account Overlap (Self + Spouse) | {h['cross_count']} stocks with share-level exit/part-exit plan | "
            f"[{os.path.basename(stocks_filename)}](./{os.path.basename(stocks_filename)}) |" if stocks_filename else
            f"| Cross-Account Overlap (Self + Spouse) | {h['cross_count']} stocks | - |",
            f"| Loss-Making Tails (< Rs. 25k) | {h['weak_exits']} Full Harvest · {h['part_trims']} Part-Exit (50%) · {h['quality_holds']} Quality Hold | "
            f"[{os.path.basename(stocks_filename)}](./{os.path.basename(stocks_filename)}) |" if stocks_filename else
            f"| Loss-Making Tails (< Rs. 25k) | {h['weak_exits']} Full · {h['part_trims']} Part · {h['quality_holds']} Hold | - |",
            f"| Profitable Micro-Stocks (< Rs. 25k) | {h['gain_prunes']} Prune/Exit · {h['gain_keeps']} Keep/Consolidate | "
            f"[{os.path.basename(stocks_filename)}](./{os.path.basename(stocks_filename)}) |" if stocks_filename else
            f"| Profitable Micro-Stocks (< Rs. 25k) | {h['gain_prunes']} Prune · {h['gain_keeps']} Keep | - |",
            f"| Regular → Direct MF Switches | Exact unit plan + Direct MF / Tax playbook | "
            f"[{os.path.basename(mf_filename)}](./{os.path.basename(mf_filename)}) |" if mf_filename else
            "| Regular → Direct MF Switches | Unit switch plan | - |",
        ])

    if cadence in ("monthly", "all"):
        surplus = data["surplus"]
        lines.extend([
            "",
            f"## 4. Monthly Surplus Deployment Plan (Budget: Rs. {surplus:,.0f}/month)",
            "",
        ])
        if data["total_req_sip"] > surplus:
            lines.append(
                f"> **Funding Gap Alert:** Required SIP (`Rs. {data['total_req_sip']:,.0f}/mo`) exceeds surplus (`Rs. {surplus:,.0f}/mo`) by **Rs. {data['total_req_sip'] - surplus:,.0f}/mo**. Prioritizing by goal rank."
            )
            lines.append("")
        lines.extend([
            "| Goal | Target | Status | Monthly SIP | Required SIP | Recommended Mix |",
            "| :--- | :--- | :--- | ---: | ---: | :--- |",
        ])
        for row in data["allocations"]:
            lines.append(
                f"| {_md_cell(row['label'])} | {row['target_year']} ({row['yrs']:.0f}y) | {row['status']} | "
                f"**Rs. {row['alloc_sip']:,.0f}** | Rs. {row['req_sip']:,.0f} | {_md_cell(row['mix_label'])} |"
            )
        if data["unallocated"] > 0:
            lines.append(f"\n- **Unallocated Surplus:** Rs. {data['unallocated']:,.0f}/mo")

    if data["yearly_summary"] is not None:
        ys = data["yearly_summary"]
        lines.extend([
            "",
            "## 5. Yearly Tax, Rebalance & Glide-Path Summary",
            "",
            f"- **Annual Rebalance Window (Feb 1 – Mar 15):** Restore target Equity (`~{data['target_eq_pct']:.0f}%` vs. current `{data['actual_eq_pct']:.1f}%`), harvest Self PAN weak losses, switch Rs. {ys['loss_offset_created']:,.0f} loss FOF + up to Rs. {ys['ltcg_limit']:,.0f} Equity LTCG → Direct MFs.",
            f"- **Spouse PAN (`Zerodha`):** Separate Rs. {ys['annual_ltcg_limit']:,.0f} LTCG exemption & loss pool (do not mix with Self PAN); review Sec 64(1A) minor clubbing rules in the Mutual Funds report.",
            f"- **Glide-Path Check:** At age {ys['glide_age']} (in {ys['glide_yrs_left']:.1f} yrs), shift 5%/yr from Equity to Debt (plus T-24 month college glide).",
        ])
        if not ys["corp_nps_enrolled"] and ys["years_to_retire"] > 0:
            lines.append(
                f"- **FY Start Reminder (April 1 – May 31):** Opt into **Corporate NPS u/s 80CCD(2)** via HR/payroll "
                f"(up to {ys['corp_nps_pct']}% of Basic+DA tax-deductible in New Regime) "
                f"and reset `realized_ltcg_fy = 0` for fresh Rs. {ys['annual_ltcg_limit']:,.0f} LTCG switches."
            )
        else:
            lines.append(
                f"- **FY Start Reminder (April 1 – May 31):** Review Corporate NPS allocation (up to 75% Equity), "
                f"reset `realized_ltcg_fy = 0`, and fund PPF/SSY before Apr 5."
            )

    if data.get("ledger_summary"):
        ls = data["ledger_summary"]
        sips = ", ".join(ls.get("sip_stocks", [])) or "None"
        lines.extend([
            "",
            "## 6. ICICI Equity Transaction Ledger Audit",
            "",
            f"- **History Loaded:** {ls.get('total_txns', 0)} trades ({ls.get('buy_txns', 0)} Buys / {ls.get('sell_txns', 0)} Sells, {ls.get('min_date', '')} to {ls.get('max_date', '')}) across {ls.get('matched_holdings', 0)} open ICICI equities.",
            f"- **{ls.get('fy_label', 'Current FY')} Realized Tax Gains:** LTCG **Rs. {ls.get('fy_realized_ltcg', 0.0):+,.0f}** · STCG **Rs. {ls.get('fy_realized_stcg', 0.0):+,.0f}** ({ls.get('fy_sell_count', 0)} sell fills).",
            f"- **Cumulative Brokerage & Charges:** Rs. {ls.get('total_brokerage', 0.0):,.0f} brokerage + Rs. {ls.get('total_txn_charges', 0.0) + ls.get('total_stamp_duty', 0.0):,.0f} charges/stamp duty.",
            f"- **Active ICICI Equity SIPs (3+ buy months in 1Y):** {sips}",
        ])

    return "\n".join(lines) + "\n"


def archive_old_reports(outdir: str, ref_date: date) -> list[str]:
    """Move dated report files older than `ref_date` into `outdir/archive/`."""
    if not os.path.isdir(outdir):
        return []
    prefix = ref_date.isoformat()
    archive_dir = os.path.join(outdir, "archive")
    moved: list[str] = []
    for name in sorted(os.listdir(outdir)):
        src_path = os.path.join(outdir, name)
        if not os.path.isfile(src_path):
            continue
        if name.startswith(prefix):
            continue
        if not (name.endswith(".md") or name.endswith(".txt")):
            continue
        os.makedirs(archive_dir, exist_ok=True)
        dst_path = os.path.join(archive_dir, name)
        shutil.move(src_path, dst_path)
        moved.append(dst_path)
    return moved


def write_all_reports(
    outdir: str,
    holdings: pd.DataFrame,
    fds: pd.DataFrame,
    profile: dict,
    other_assets: dict,
    ref_date: date,
    cadence: str = "all",
    fundamentals: dict[str, dict] | None = None,
    mf_analytics: dict[str, dict] | None = None,
    ledger_stats: dict | None = None,
    other_investments: pd.DataFrame | None = None,
    verifications: dict[str, dict] | None = None,
    sector_kpis: dict[str, dict] | None = None,
) -> dict[str, str]:
    """Generate and write Markdown Summary, Stocks, and Mutual Funds report files."""
    os.makedirs(outdir, exist_ok=True)
    prefix = ref_date.isoformat()
    summary_path = os.path.join(outdir, f"{prefix}_guidance_plan.md")
    stocks_path = os.path.join(outdir, f"{prefix}_stocks_plan.md")
    mf_path = os.path.join(outdir, f"{prefix}_mutual_funds_plan.md")

    inv = profile.get("investor", {})
    spouse = profile.get("spouse", {})
    broker_val = holdings["current_value"].sum() if not holdings.empty else 0.0
    fd_total = fds["principal"].sum() if not fds.empty else 0.0
    cash_total = (
        float(inv.get("liquid_cash_and_savings", 0))
        + float(spouse.get("liquid_cash_and_savings", 0))
        + fd_total
    )
    oi_sum = _summarize_other_investments_df(other_investments)
    govt = other_assets.get("fixed_income_govt", {})
    govt_total = sum(
        float(govt.get(k, 0))
        for k in ["epf_balance", "ppf_balance", "nps_balance", "ssy_balance"]
    ) + oi_sum["govt"]
    re_invest_val = sum(
        float(x.get("current_est_value", 0))
        for x in other_assets.get("real_estate_and_land", [])
        if x.get("type") != "self_occupied"
    ) + oi_sum["re_invest"]
    investable_nw = (
        broker_val + cash_total + govt_total + re_invest_val + oi_sum["gold"] + oi_sum["bonds_other"]
    )

    stocks_txt = build_stocks_report(
        holdings,
        profile,
        ref_date,
        fundamentals=fundamentals,
        investable_net_worth=investable_nw,
        ledger_stats=ledger_stats,
        verifications=verifications,
        sector_kpis=sector_kpis,
    )
    mf_txt = build_mutual_funds_report(
        holdings, profile, ref_date, mf_analytics=mf_analytics, ledger_stats=ledger_stats
    )
    summary_txt = build_summary_report(
        holdings,
        fds,
        profile,
        other_assets,
        ref_date,
        cadence=cadence,
        fundamentals=fundamentals,
        stocks_filename=stocks_path,
        mf_filename=mf_path,
        ledger_stats=ledger_stats,
        other_investments=other_investments,
    )

    for path, content in [
        (summary_path, summary_txt),
        (stocks_path, stocks_txt),
        (mf_path, mf_txt),
    ]:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    return {
        "summary_path": summary_path,
        "stocks_path": stocks_path,
        "mf_path": mf_path,
        "summary_text": summary_txt,
        "stocks_text": stocks_txt,
        "mf_text": mf_txt,
    }


def _is_etf_symbol(sym: str) -> bool:
    u = str(sym or "").strip().upper()
    return (
        any(k in u for k in ("BEES", "IETF", "ETF", "LIQUIDCASE"))
        or u in ("MON100", "MAFANG", "NIFTYBEES", "JUNIORBEES", "MID150BEES", "BANKBEES", "NEXT50IETF", "BSE500IETF")
    )


def _score_opportunity_stock(
    sym: str,
    target_price: float,
    thesis: str,
    fund: dict | None,
    sk: dict | None,
    ai_raw: dict | None,
    held_qty: int,
    held_val: float,
    cap_room: float,
    unique_eq_count: int,
    cmp_fallback: float = 0.0,
    ident_o: dict | None = None,
    source: str = "Watchlist",
    pct_from_52w_high: float | None = None,
) -> dict:
    """Evaluate a Watchlist or Market-Scan equity candidate using the 3-axis IPS scorer and caps."""
    cmp_px = float((fund or {}).get("last_price") or cmp_fallback or 0.0)
    sig = assess_stock_signal(fund, is_loss=False, is_micro=False)
    qe = evaluate_pre_exit_quantitatively(
        sym,
        fund,
        ai_entry=ai_raw,
        holding_ctx={"qty": held_qty, "val": held_val, "pnl": 0.0},
        sector_kpis=sk,
    )
    score = int(qe["score"])
    cov = int(qe["coverage_pct"])
    mos_pct = ((target_price - cmp_px) / target_price * 100.0) if (target_price > 0 and cmp_px > 0) else None

    if cov < 55:
        opp_call = "VERIFY / REFRESH DATA"
        opp_kind = "VERIFY"
    elif held_val > 0 and cap_room < 5000:
        opp_call = "AT 8% CAP LIMIT (HOLD)"
        opp_kind = "HOLD"
    elif score >= 68 and (target_price <= 0 or (cmp_px > 0 and cmp_px <= target_price)):
        if unique_eq_count > 20 and held_qty == 0:
            opp_call = "WATCH (IPS >20 Stock Cap)"
            opp_kind = "WATCH"
        else:
            opp_call = "BUY / ACCUMULATE"
            opp_kind = "BUY"
    elif score >= 58:
        opp_call = "WATCH / WAIT FOR DIP"
        opp_kind = "WATCH"
    else:
        opp_call = "AVOID / WEAK"
        opp_kind = "AVOID"

    buy_budget = min(25000.0, cap_room)
    buy_qty = max(1, int(buy_budget // cmp_px)) if (opp_kind == "BUY" and cmp_px > 0 and buy_budget >= cmp_px) else 0
    ident = ident_o or {}
    return {
        "symbol": sym,
        "is_etf": False,
        "source": source,
        "company_name": ident.get("company_name") or _format_company_name((fund or {}).get("company_name") or (fund or {}).get("scr_company_name"), sym),
        "isin": ident.get("isin") or str((fund or {}).get("isin") or "").strip().upper(),
        "broker_symbol": ident.get("broker_symbol") or sym,
        "cmp": round(cmp_px, 2),
        "target_price": round(target_price, 2),
        "mos_pct": round(mos_pct, 1) if mos_pct is not None else None,
        "pct_from_52w_high": pct_from_52w_high,
        "thesis": thesis,
        "held_qty": held_qty,
        "held_val": round(held_val, 0),
        "cap_room": round(cap_room, 0),
        "sig_verdict": sig["verdict"],
        "sig_summary": sig["summary"],
        "quant_eval": qe,
        "ai_verdict": extract_ai_verdict_gist(ai_raw),
        "opp_call": opp_call,
        "opp_kind": opp_kind,
        "buy_qty": buy_qty,
    }


def _classify_nse_etf_category(sym: str, asset_txt: str) -> str:
    txt = f"{sym} {asset_txt}".upper()
    if any(k in txt for k in ("LIQUID", "OVERNIGHT", "1D RATE", "GILT", "BHARAT BOND")):
        return "Liquid / Debt ETF"
    if any(k in txt for k in ("GOLD", "SILVER")):
        return "Gold / Silver ETF"
    if any(k in txt for k in ("MIDCAP", "MID150", "NEXT 50", "NEXT50", "JUNIOR", "500")):
        return "Mid / Next 50 / Broad ETF"
    if any(k in txt for k in ("NIFTY 50", "NIFTYBEES", "NIFTYIETF", "SENSEX", "NIFTY 100", "NIFTY100")):
        return "Nifty / Sensex Core ETF"
    return "Sector / Intl ETF"


def build_opportunities_data(
    watchlist: dict | None,
    holdings: pd.DataFrame,
    investable_net_worth: float,
    ref_date: date,
    fundamentals: dict[str, dict] | None = None,
    verifications: dict[str, dict] | None = None,
    sector_kpis: dict[str, dict] | None = None,
    price_map: dict[str, float] | None = None,
    etf_liquidity: dict[str, dict] | None = None,
    sell_proceeds_est: float = 0.0,
    actual_eq_pct: float | None = None,
    target_eq_pct: float | None = None,
    market_scan: dict | None = None,
) -> dict:
    """Evaluate Watchlist & NSE Market Scan Candidates + iNAV Gate feeding Tab 7."""
    items_raw = (watchlist or {}).get("items") or []
    fund_map = fundamentals or {}
    sk_map = sector_kpis or {}
    etf_liq_map = etf_liquidity or {}
    verif_map = enrich_verifications_with_freshness(verifications or {})
    px_map = price_map or {}

    held_val_by_sym: dict[str, float] = {}
    held_qty_by_sym: dict[str, int] = {}
    unique_eq_count = 0
    eq_opp = holdings[~holdings.apply(is_mutual_fund_row, axis=1)] if not holdings.empty else pd.DataFrame()
    _, id_by_sym_opp = _build_stock_identity_lookup(eq_opp, fund_map)
    if not holdings.empty:
        eq = eq_opp
        direct_eq = eq[eq["asset_class"] == "Direct Equity"]
        unique_eq_count = int(direct_eq["symbol"].nunique())
        for sym_k, grp in eq.groupby("symbol"):
            held_val_by_sym[str(sym_k).upper()] = float(grp["current_value"].sum())
            held_qty_by_sym[str(sym_k).upper()] = int(round(float(grp["qty"].sum())))

    nw = max(0.0, float(investable_net_worth or 0.0))
    cap_limit = 0.08 * nw if nw > 0 else 250000.0

    # Post-Sell ETF Redeployment Plan (triggered by Stock SELL / TRIM proceeds)
    proceeds = max(0.0, float(sell_proceeds_est or 0.0))
    planning_budget = proceeds if proceeds > 0 else 100000.0
    eq_overweight = (
        actual_eq_pct is not None
        and target_eq_pct is not None
        and float(actual_eq_pct) > float(target_eq_pct) + 1.0
    )
    if eq_overweight:
        redeploy_weights = [
            ("LIQUIDCASE", "Zerodha Nifty 1D Rate Liquid ETF", 35, "Cash / Liquid Buffer — pulls equity overweight back toward target %"),
            ("NIFTYBEES", "Nippon India ETF Nifty 50 BeES", 35, "Large-Cap Core Anchor (~Rs. 160Cr+/day liquidity, flat 1Y valuation)"),
            ("MID150BEES", "Nippon India ETF Nifty Midcap 150", 20, "1-ticker diversified Midcap growth replacing fragmented small stocks"),
            ("JUNIORBEES", "Nippon India ETF Nifty Next 50", 10, "Liquid Nifty Next 50 growth kicker"),
        ]
    else:
        redeploy_weights = [
            ("NIFTYBEES", "Nippon India ETF Nifty 50 BeES", 45, "Large-Cap Core Anchor (~Rs. 160Cr+/day liquidity, flat 1Y valuation)"),
            ("MID150BEES", "Nippon India ETF Nifty Midcap 150", 25, "1-ticker diversified Midcap growth replacing fragmented small stocks"),
            ("JUNIORBEES", "Nippon India ETF Nifty Next 50", 15, "Liquid Nifty Next 50 growth kicker"),
            ("LIQUIDCASE", "Zerodha Nifty 1D Rate Liquid ETF", 15, "Liquid dry powder for dips & emergencies"),
        ]

    redeploy_buckets: list[dict] = []
    redeploy_amt_by_sym: dict[str, float] = {}
    for sym_e, name_e, pct_w, role_e in redeploy_weights:
        liq = etf_liq_map.get(sym_e) or {}
        ltp_e = float(liq.get("ltp") or px_map.get(sym_e) or (fund_map.get(sym_e) or {}).get("last_price") or 0.0)
        inav_e = liq.get("inav")
        prem_e = liq.get("premium_pct")
        trd_e = liq.get("turnover_cr")
        target_amt = round(planning_budget * pct_w / 100.0, 0)
        redeploy_amt_by_sym[sym_e] = target_amt
        qty_e = int(target_amt // ltp_e) if ltp_e > 0 else 0
        redeploy_buckets.append({
            "symbol": sym_e,
            "name": name_e,
            "alloc_pct": pct_w,
            "target_amt": target_amt,
            "ltp": round(ltp_e, 2),
            "inav": round(float(inav_e), 2) if inav_e else None,
            "premium_pct": prem_e,
            "turnover_cr": trd_e,
            "chg_365d": liq.get("per_change_365d"),
            "buy_qty": qty_e,
            "role": role_e,
        })

    redeploy_plan = {
        "sell_proceeds_est": round(proceeds, 0),
        "planning_budget": round(planning_budget, 0),
        "is_sample_budget": proceeds <= 0,
        "eq_overweight": eq_overweight,
        "actual_eq_pct": round(float(actual_eq_pct), 1) if actual_eq_pct is not None else None,
        "target_eq_pct": round(float(target_eq_pct), 1) if target_eq_pct is not None else None,
        "buckets": redeploy_buckets,
    }

    evaluated: list[dict] = []
    for item in items_raw:
        sym = str(item.get("symbol") or "").strip().upper()
        if not sym:
            continue
        target_price = float(item.get("target_price") or 0.0)
        thesis = str(item.get("thesis") or "").strip()
        fund = fund_map.get(sym)
        sk = sk_map.get(sym)
        ai_raw = verif_map.get(sym)
        held_val = held_val_by_sym.get(sym, 0.0)
        held_qty = held_qty_by_sym.get(sym, 0)
        cap_room = max(0.0, cap_limit - held_val)

        if _is_etf_symbol(sym):
            liq = etf_liq_map.get(sym) or {}
            cmp_px = float(liq.get("ltp") or (fund or {}).get("last_price") or px_map.get(sym) or 0.0)
            inav_v = liq.get("inav")
            prem_v = liq.get("premium_pct")
            trd_cr = liq.get("turnover_cr")
            chg_365d = liq.get("per_change_365d")
            mos_pct = ((target_price - cmp_px) / target_price * 100.0) if (target_price > 0 and cmp_px > 0) else None

            etf_score = 50
            if trd_cr is not None:
                etf_score += 25 if trd_cr >= 10.0 else (15 if trd_cr >= 2.0 else 0)
            elif liq.get("ltp"):
                etf_score += 15
            if prem_v is not None:
                if abs(prem_v) <= 0.75:
                    etf_score += 20
                elif abs(prem_v) <= 1.5:
                    etf_score += 10
                elif prem_v > 2.0:
                    etf_score -= 30
            elif liq.get("ltp"):
                etf_score += 10
            etf_score = max(0, min(100, etf_score))

            etf_pillars: list[str] = []
            if trd_cr is not None:
                etf_pillars.append(f"Turnover Rs. {trd_cr:.1f}Cr/day")
            if inav_v is not None:
                etf_pillars.append(f"iNAV Rs. {float(inav_v):.2f}")
            if prem_v is not None:
                etf_pillars.append(f"Prem {prem_v:+.2f}%")
            if chg_365d is not None:
                etf_pillars.append(f"1Y {chg_365d:+.1f}%")
            if not etf_pillars:
                etf_pillars.append("Click Refresh Watchlist for live NSE ETF iNAV")

            if prem_v is not None and prem_v > 2.0:
                opp_call = f"AVOID PREMIUM ({prem_v:+.1f}% vs iNAV)"
                opp_kind = "AVOID"
            elif ("GOLD" in sym or "SILVER" in sym) and held_val >= 300000:
                opp_call = "HOLD / METALS ALREADY COVERED"
                opp_kind = "HOLD"
            elif trd_cr is not None and trd_cr < 1.5:
                opp_call = f"WATCH / THIN ETF (Rs. {trd_cr:.1f}Cr)"
                opp_kind = "WATCH"
            else:
                opp_call = "BUY / REDEPLOY (ETF)"
                opp_kind = "BUY"

            alloc_budget = redeploy_amt_by_sym.get(sym) or min(25000.0, cap_room)
            buy_qty = max(1, int(alloc_budget // cmp_px)) if (opp_kind == "BUY" and cmp_px > 0 and alloc_budget >= cmp_px) else 0
            qe = {
                "symbol": sym,
                "score": etf_score,
                "coverage_pct": 100 if liq else 65,
                "quality_score": etf_score,
                "trajectory": "PASSIVE INDEX / ETF",
                "valuation_label": f"iNAV Prem {prem_v:+.2f}%" if prem_v is not None else "Use Limit Near iNAV",
                "final_call": opp_call,
                "action_kind": "INVEST" if opp_kind == "BUY" else ("HOLD" if opp_kind == "HOLD" else "TRIM"),
                "pillars": etf_pillars,
            }
            ident_o = id_by_sym_opp.get(sym, {})
            evaluated.append({
                "symbol": sym,
                "is_etf": True,
                "company_name": ident_o.get("company_name") or liq.get("asset") or sym,
                "isin": ident_o.get("isin") or "",
                "broker_symbol": ident_o.get("broker_symbol") or sym,
                "cmp": round(cmp_px, 2),
                "target_price": round(target_price, 2),
                "mos_pct": round(mos_pct, 1) if mos_pct is not None else None,
                "thesis": thesis,
                "held_qty": held_qty,
                "held_val": round(held_val, 0),
                "cap_room": round(cap_room, 0),
                "sig_verdict": "ETF / Passive",
                "sig_summary": liq.get("status") or "",
                "quant_eval": qe,
                "ai_verdict": extract_ai_verdict_gist(ai_raw),
                "opp_call": opp_call,
                "opp_kind": opp_kind,
                "buy_qty": buy_qty,
            })
            continue

        evaluated.append(_score_opportunity_stock(
            sym=sym,
            target_price=target_price,
            thesis=thesis,
            fund=fund,
            sk=sk,
            ai_raw=ai_raw,
            held_qty=held_qty,
            held_val=held_val,
            cap_room=cap_room,
            unique_eq_count=unique_eq_count,
            cmp_fallback=float(px_map.get(sym) or 0.0),
            ident_o=id_by_sym_opp.get(sym, {}),
            source="Watchlist",
        ))

    wl_syms = {str(r["symbol"]).upper() for r in evaluated}

    # NSE ETF Bulk Market Scan (rank liquid core ETFs + surface premium traps)
    etf_market_scan: list[dict] = []
    for sym_e, liq in etf_liq_map.items():
        ltp_e = float(liq.get("ltp") or 0.0)
        if ltp_e <= 0:
            continue
        prem_e = liq.get("premium_pct")
        trd_e = liq.get("turnover_cr")
        gate_ok = bool(
            (trd_e is None or float(trd_e) >= 1.5)
            and (prem_e is None or abs(float(prem_e)) <= 1.5)
        )
        cat_e = _classify_nse_etf_category(sym_e, str(liq.get("asset") or ""))
        if prem_e is not None and float(prem_e) > 2.0:
            gate_note = f"BLOCKED (+{float(prem_e):.1f}% Prem)"
        elif trd_e is not None and float(trd_e) < 1.5:
            gate_note = f"THIN (Rs. {float(trd_e):.1f}Cr/d → Coin MF)"
        else:
            gate_note = "PASS (Feeds Tab 7 ETFs)"
        etf_market_scan.append({
            "symbol": sym_e,
            "name": str(liq.get("asset") or sym_e),
            "category": cat_e,
            "ltp": round(ltp_e, 2),
            "inav": round(float(liq["inav"]), 2) if liq.get("inav") else None,
            "premium_pct": prem_e,
            "turnover_cr": trd_e,
            "chg_365d": liq.get("per_change_365d"),
            "gate_ok": gate_ok,
            "gate_note": gate_note,
            "in_watchlist": sym_e in wl_syms,
            "held_val": round(held_val_by_sym.get(sym_e, 0.0), 0),
        })
    cat_prio = {"Nifty / Sensex Core ETF": 0, "Mid / Next 50 / Broad ETF": 1, "Liquid / Debt ETF": 2, "Gold / Silver ETF": 3, "Sector / Intl ETF": 4}
    etf_market_scan.sort(key=lambda e: (0 if e["gate_ok"] else 1, cat_prio.get(e["category"], 9), -(float(e["turnover_cr"] or 0.0))))
    etf_market_scan = etf_market_scan[:24]

    # NSE Index (Nifty 50 Quality Dip) Market Scan Candidates
    stock_market_scan: list[dict] = []
    for mc in ((market_scan or {}).get("candidates") or []):
        sym_m = str(mc.get("symbol") or "").strip().upper()
        if not sym_m:
            continue
        hv = held_val_by_sym.get(sym_m, 0.0)
        hq = held_qty_by_sym.get(sym_m, 0)
        pct_hi = mc.get("pct_from_52w_high")
        ind_m = str(mc.get("industry") or "").strip()
        thesis_m = f"Nifty 50 Dip Scan{f' ({pct_hi:+.1f}% vs 52W High)' if pct_hi is not None else ''}{f' · {ind_m}' if ind_m else ''}"
        scored_m = _score_opportunity_stock(
            sym=sym_m,
            target_price=0.0,
            thesis=thesis_m,
            fund=fund_map.get(sym_m),
            sk=sk_map.get(sym_m),
            ai_raw=verif_map.get(sym_m),
            held_qty=hq,
            held_val=hv,
            cap_room=max(0.0, cap_limit - hv),
            unique_eq_count=unique_eq_count,
            cmp_fallback=float(mc.get("last_price") or px_map.get(sym_m) or 0.0),
            ident_o={"company_name": mc.get("company_name") or sym_m},
            source="Nifty 50 Scan",
            pct_from_52w_high=pct_hi,
        )
        scored_m["in_watchlist"] = sym_m in wl_syms
        stock_market_scan.append(scored_m)

    order_rank = {"BUY": 0, "WATCH": 1, "HOLD": 2, "VERIFY": 3, "AVOID": 4}
    evaluated.sort(key=lambda r: (order_rank.get(r["opp_kind"], 9), -int(r["quant_eval"]["score"]), r["symbol"]))
    stock_market_scan.sort(key=lambda r: (order_rank.get(r["opp_kind"], 9), -int(r["quant_eval"]["score"]), r["symbol"]))

    qual_by_sym: dict[str, dict] = {}
    for r in evaluated + stock_market_scan:
        if not r.get("is_etf") and r.get("opp_kind") == "BUY" and r["symbol"] not in qual_by_sym:
            qual_by_sym[r["symbol"]] = r
    qualified_buy_stocks = sorted(qual_by_sym.values(), key=lambda r: (-int(r["quant_eval"]["score"]), r["symbol"]))

    return {
        "ref_date": str(ref_date),
        "unique_eq_count": unique_eq_count,
        "stock_cap_alert": unique_eq_count > 20,
        "redeploy_plan": redeploy_plan,
        "items": evaluated,
        "etf_market_scan": etf_market_scan,
        "stock_market_scan": stock_market_scan,
        "market_scan_at": str((market_scan or {}).get("scanned_at") or ""),
        "qualified_buy_stocks": qualified_buy_stocks,
        "buy_count": sum(1 for r in evaluated if r["opp_kind"] == "BUY"),
        "watch_count": sum(1 for r in evaluated if r["opp_kind"] == "WATCH"),
    }
