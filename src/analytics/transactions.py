"""FIFO lot tax classification (LTCG vs STCG), FY realized P&L, and SIP audit for ICICI equity ledger."""

from datetime import date, timedelta
import pandas as pd


def _fy_bounds(ref_date: date) -> tuple[date, date, str]:
    start_year = ref_date.year if ref_date.month >= 4 else ref_date.year - 1
    fy_start = date(start_year, 4, 1)
    fy_end = date(start_year + 1, 3, 31)
    label = f"FY {start_year}-{str(start_year + 1)[-2:]}"
    return fy_start, fy_end, label


def analyze_icici_equity_ledger(
    holdings: pd.DataFrame,
    tx_df: pd.DataFrame,
    ref_date: date,
) -> dict:
    """Reconcile ICICI equity transactions via FIFO to derive LTCG/STCG lots, FY realized gains, and SIP flags."""
    fy_start, fy_end, fy_label = _fy_bounds(ref_date)
    if tx_df is None or tx_df.empty:
        return {"available": False, "fy_label": fy_label, "per_symbol": {}, "summary": {}}

    df = tx_df.copy()
    df["seq"] = range(len(df))
    df = df.sort_values(["icici_code", "tx_date", "seq"]).reset_index(drop=True)

    fy_realized_ltcg = 0.0
    fy_realized_stcg = 0.0
    fy_sell_count = 0
    recent_cutoff = ref_date - timedelta(days=365)

    code_records: list[dict] = []
    for code, grp in df.groupby("icici_code", sort=False):
        lots: list[dict] = []
        recent_buy_months: set[tuple[int, int]] = set()
        recent_buy_amt = 0.0
        last_buy_qty = 0.0
        first_buy: date | None = None
        last_buy: date | None = None

        for _, r in grp.iterrows():
            tx_dt_ts = r["tx_date"]
            tx_dt = tx_dt_ts.date() if pd.notna(tx_dt_ts) else ref_date
            qty = float(r["qty"])
            price = float(r["price"])
            act = str(r["action"]).strip().lower()

            if act == "buy":
                lots.append({"qty": qty, "price": price, "date": tx_dt})
                if first_buy is None or tx_dt < first_buy:
                    first_buy = tx_dt
                if last_buy is None or tx_dt >= last_buy:
                    last_buy = tx_dt
                    last_buy_qty = qty
                if tx_dt >= recent_cutoff:
                    recent_buy_months.add((tx_dt.year, tx_dt.month))
                    recent_buy_amt += qty * price
            elif act == "sell":
                rem = qty
                in_cur_fy = fy_start <= tx_dt <= fy_end
                if in_cur_fy:
                    fy_sell_count += 1
                while rem > 1e-6 and lots:
                    head = lots[0]
                    take = min(head["qty"], rem)
                    gain = (price - head["price"]) * take
                    held_days = (tx_dt - head["date"]).days
                    if in_cur_fy:
                        if held_days >= 365:
                            fy_realized_ltcg += gain
                        else:
                            fy_realized_stcg += gain
                    head["qty"] -= take
                    rem -= take
                    if head["qty"] <= 1e-6:
                        lots.pop(0)

        open_qty = sum(l["qty"] for l in lots)
        open_cost = sum(l["qty"] * l["price"] for l in lots)
        fifo_avg = (open_cost / open_qty) if open_qty > 0 else 0.0
        ltcg_qty = sum(l["qty"] for l in lots if (ref_date - l["date"]).days >= 365)
        stcg_qty = sum(l["qty"] for l in lots if (ref_date - l["date"]).days < 365)

        code_records.append({
            "icici_code": str(code),
            "company_name": str(grp["company_name"].iloc[0]),
            "isin": str(grp["isin"].iloc[0]),
            "open_qty": int(round(open_qty)),
            "fifo_avg": fifo_avg,
            "ltcg_qty": int(round(ltcg_qty)),
            "stcg_qty": int(round(stcg_qty)),
            "first_buy": first_buy.isoformat() if first_buy else "",
            "last_buy": last_buy.isoformat() if last_buy else "",
            "buy_months_1y": len(recent_buy_months),
            "is_sip_active": len(recent_buy_months) >= 3,
            "recent_buy_amt": round(recent_buy_amt, 0),
            "monthly_sip_est": round(recent_buy_amt / max(1, len(recent_buy_months)), 0) if len(recent_buy_months) >= 3 else 0.0,
            "last_buy_qty": int(round(last_buy_qty)),
            "brokerage_paid": float(grp["brokerage"].sum()),
            "charges_paid": float(grp["txn_charges"].sum() + grp["stamp_duty"].sum()),
            "lots": lots,
        })

    # Reconcile ICICI codes cleanly to ICICI Direct holdings symbols
    per_symbol: dict[str, dict] = {}
    used_codes: set[str] = set()
    if holdings is not None and not holdings.empty:
        icici_eq = holdings[
            (holdings["broker"] == "ICICI Direct")
            & (~holdings["plan_type"].isin(["Direct", "Regular"]))
            & (~holdings["asset_class"].astype(str).str.contains("MF"))
        ]
        by_sym = icici_eq.groupby("symbol").agg(
            qty=("qty", "sum"),
            avg_price=("avg_price", "first"),
            ltp=("current_price", "first"),
        ).reset_index()

        rec_by_code = {r["icici_code"]: r for r in code_records}
        open_recs = [r for r in code_records if r["open_qty"] > 0]

        for _, hr in by_sym.iterrows():
            sym = str(hr["symbol"]).strip().upper()
            h_qty = int(round(float(hr["qty"])))
            h_avg = float(hr["avg_price"])
            h_ltp = float(hr["ltp"])

            match = None
            if sym in rec_by_code and rec_by_code[sym]["icici_code"] not in used_codes and rec_by_code[sym]["open_qty"] == h_qty:
                match = rec_by_code[sym]
            else:
                cands = [r for r in open_recs if r["open_qty"] == h_qty and r["icici_code"] not in used_codes]
                if len(cands) == 1:
                    match = cands[0]
                elif len(cands) > 1:
                    match = min(cands, key=lambda r: abs(r["fifo_avg"] - h_avg))

            if match is None:
                continue
            used_codes.add(match["icici_code"])

            ltcg_pnl = sum(
                (h_ltp - l["price"]) * l["qty"]
                for l in match["lots"]
                if (ref_date - l["date"]).days >= 365
            )
            stcg_pnl = sum(
                (h_ltp - l["price"]) * l["qty"]
                for l in match["lots"]
                if (ref_date - l["date"]).days < 365
            )
            per_symbol[sym] = {
                "symbol": sym,
                "icici_code": match["icici_code"],
                "company_name": match["company_name"],
                "isin": match["isin"],
                "open_qty": match["open_qty"],
                "fifo_avg": match["fifo_avg"],
                "ltcg_qty": match["ltcg_qty"],
                "stcg_qty": match["stcg_qty"],
                "ltcg_pnl": ltcg_pnl,
                "stcg_pnl": stcg_pnl,
                "first_buy": match["first_buy"],
                "last_buy": match["last_buy"],
                "buy_months_1y": match["buy_months_1y"],
                "is_sip_active": match["is_sip_active"],
                "recent_buy_amt": match["recent_buy_amt"],
                "monthly_sip_est": match["monthly_sip_est"],
                "last_buy_qty": match["last_buy_qty"],
                "brokerage_paid": match["brokerage_paid"],
                "charges_paid": match["charges_paid"],
            }

    sip_stocks = sorted(s for s, info in per_symbol.items() if info["is_sip_active"])
    min_dt = df["tx_date"].min()
    max_dt = df["tx_date"].max()

    return {
        "available": True,
        "fy_label": fy_label,
        "per_symbol": per_symbol,
        "summary": {
            "total_txns": int(len(df)),
            "buy_txns": int((df["action"].str.lower() == "buy").sum()),
            "sell_txns": int((df["action"].str.lower() == "sell").sum()),
            "unique_symbols": int(df["icici_code"].nunique()),
            "matched_holdings": len(per_symbol),
            "min_date": min_dt.date().isoformat() if pd.notna(min_dt) else "",
            "max_date": max_dt.date().isoformat() if pd.notna(max_dt) else "",
            "total_brokerage": float(df["brokerage"].sum()),
            "total_txn_charges": float(df["txn_charges"].sum()),
            "total_stamp_duty": float(df["stamp_duty"].sum()),
            "fy_realized_ltcg": fy_realized_ltcg,
            "fy_realized_stcg": fy_realized_stcg,
            "fy_sell_count": fy_sell_count,
            "sip_stocks": sip_stocks,
        },
    }
