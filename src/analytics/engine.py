from datetime import date, datetime
import pandas as pd

from src.ingest.fundamentals import assess_stock_signal


def compute_age(dob_str: str, ref_date: date) -> float:
    dob = datetime.strptime(dob_str, "%Y-%m-%d").date()
    return round((ref_date - dob).days / 365.25, 2)


def recommend_goal_mix(years_left: float) -> tuple[str, float]:
    if years_left <= 2:
        return "100% Liquid / Arbitrage / Short-Term Debt (Capital Protection)", 0.065
    elif years_left <= 5:
        return "65% Aggressive Hybrid + 35% Corporate Bond/Debt", 0.095
    elif years_left <= 9:
        return "85% Flexi/Multi-Cap Equity + 15% Debt", 0.115
    else:
        return "95% Equity (Flexi/Mid/Small) + 5% Gold/Debt", 0.120


def required_monthly_sip(target_future_val: float, existing_corpus: float, r_annual: float, years: float) -> float:
    if years <= 0:
        return 0.0
    fv_existing = existing_corpus * ((1 + r_annual) ** years)
    shortfall = max(0.0, target_future_val - fv_existing)
    if shortfall == 0:
        return 0.0
    r_m = r_annual / 12.0
    months = int(round(years * 12))
    factor = (((1 + r_m) ** months - 1) / r_m) * (1 + r_m)
    return shortfall / factor


def _upcoming_purchases(
    other_assets: dict, ref_date: date, horizon_months: float = 24.0
) -> list[tuple[dict, date, float]]:
    """Return planned purchases due within `horizon_months` of `ref_date`."""
    upcoming = []
    for p in other_assets.get("planned_purchases", []):
        t_date = datetime.strptime(p["target_date"], "%Y-%m-%d").date()
        mos_left = (t_date - ref_date).days / 30.44
        if 0 <= mos_left <= horizon_months:
            upcoming.append((p, t_date, mos_left))
    return upcoming


def _build_fd_maturity_alerts(
    fds: pd.DataFrame,
    ref_date: date,
    slab_pct: float,
    cash_total: float,
    emergency_min: float,
    liabilities: list[dict],
    spouse_slab_pct: float | None = None,
) -> list[str]:
    """Generate alerts for FDs maturing within 30 days with buffer-aware deployment advice."""
    if fds.empty:
        return []

    high_rate_loans = [
        l for l in liabilities if float(l.get("interest_rate_pct", 0)) > 7.5
    ]
    top_loan = (
        max(high_rate_loans, key=lambda l: float(l.get("interest_rate_pct", 0)))
        if high_rate_loans
        else None
    )

    alerts = []
    for _, r in fds.iterrows():
        if pd.isna(r["maturity_date"]):
            continue
        days_left = (r["maturity_date"].date() - ref_date).days
        if not (0 <= days_left <= 30):
            continue

        principal = float(r["principal"])
        holder = str(r.get("holder", "Self")).strip() or "Self"
        eff_slab = (
            float(spouse_slab_pct)
            if spouse_slab_pct is not None and holder.lower().startswith(("spouse", "wife"))
            else float(slab_pct)
        )
        post_tax_rate = float(r["interest_rate"]) * (1 - eff_slab / 100.0)
        cash_excluding_fd = cash_total - principal

        if cash_excluding_fd >= emergency_min:
            if top_loan is not None:
                action = (
                    f"Emergency reserve funded; prepay {top_loan['lender']} "
                    f"(@ {float(top_loan['interest_rate_pct']):.2f}%) or move to Arbitrage/Debt MF."
                )
            else:
                action = "Emergency reserve funded; deploy into Arbitrage/Debt MF."
        elif cash_total >= emergency_min:
            shortfall = emergency_min - cash_excluding_fd
            deployable = principal - shortfall
            target = (
                f"prepay {top_loan['lender']} (@ {float(top_loan['interest_rate_pct']):.2f}%)"
                if top_loan is not None
                else "Arbitrage/Debt MF"
            )
            action = (
                f"Retain Rs. {shortfall:,.0f} to keep Rs. {emergency_min:,.0f} emergency reserve intact; "
                f"deploy Rs. {deployable:,.0f} to {target}."
            )
        else:
            action = (
                f"Emergency reserve underfunded (Rs. {cash_total:,.0f} < Rs. {emergency_min:,.0f}); "
                f"retain/renew in Emergency Reserve (FD/Liquid)."
            )

        alerts.append(
            f"  * [FD MATURITY ALERT - {days_left} DAYS] {r['fd_id']} ({r['bank']}) Rs. {principal:,.0f} "
            f"matures on {r['maturity_date'].date()} (post-tax yield ~{post_tax_rate:.2f}%). "
            f"Auto-renew={r['auto_renew']}. {action}"
        )
    return alerts


def analyze_fd_vs_mf(
    fds: pd.DataFrame | None,
    profile: dict,
    ref_date: date,
    cash_total: float = 0.0,
    emergency_min: float = 0.0,
    arb_gross_pct: float = 7.00,
) -> dict:
    """Compare each Fixed Deposit's post-tax yield vs. Direct Arbitrage MF & active loan prepayment."""
    inv = profile.get("investor", {})
    spouse = profile.get("spouse", {})
    self_slab = float(inv.get("tax_slab_pct", 30))
    has_spouse = bool(spouse and (spouse.get("tax_slab_pct") is not None))
    spouse_slab = float(spouse.get("tax_slab_pct", 0)) if has_spouse else None
    liabilities = profile.get("liabilities", []) or []
    top_loan = (
        max(liabilities, key=lambda l: float(l.get("interest_rate_pct", 0) or 0))
        if liabilities else None
    )
    top_loan_rate = float((top_loan or {}).get("interest_rate_pct", 0) or 0)
    top_loan_name = str((top_loan or {}).get("lender", "") or "Active Loan")

    arb_post_tax_after_ltcg = round(arb_gross_pct * (1.0 - 0.125), 2)  # 12.5% equity LTCG > 12m
    arb_post_tax_exempt = round(arb_gross_pct, 2)  # 0% within Rs. 1.25L annual equity LTCG

    if fds is None or fds.empty:
        return {
            "arb_gross_pct": arb_gross_pct,
            "arb_post_tax_ltcg_pct": arb_post_tax_after_ltcg,
            "arb_post_tax_exempt_pct": arb_post_tax_exempt,
            "self_slab_pct": self_slab,
            "spouse_slab_pct": spouse_slab,
            "top_loan_name": top_loan_name if top_loan else "",
            "top_loan_rate": top_loan_rate,
            "total_principal": 0.0,
            "weighted_gross_pct": 0.0,
            "weighted_post_tax_pct": 0.0,
            "total_extra_conservative_rs": 0.0,
            "total_extra_exempt_rs": 0.0,
            "shift_count": 0,
            "rows": [],
        }

    rows: list[dict] = []
    tot_principal = 0.0
    weighted_gross_sum = 0.0
    weighted_post_sum = 0.0
    tot_extra_cons = 0.0
    tot_extra_exempt = 0.0
    shift_count = 0
    actionable_count = 0
    protected_emergency_rs = 0.0
    actionable_move_rs = 0.0
    keep_fd_rs = 0.0
    tot_move_extra_cons = 0.0
    tot_move_extra_exempt = 0.0
    rem_emergency_need = max(0.0, float(emergency_min or 0.0))

    for _, r in fds.iterrows():
        principal = float(r.get("principal") or 0.0)
        gross_pct = float(r.get("interest_rate") or 0.0)
        holder = str(r.get("holder") or "Self").strip() or "Self"
        bank = str(r.get("bank") or "").strip()
        purpose = str(r.get("purpose") or "").strip()
        auto_renew = str(r.get("auto_renew") or "").strip()
        mat_dt = r["maturity_date"].date() if pd.notna(r.get("maturity_date")) else None
        days_left = (mat_dt - ref_date).days if mat_dt else None

        is_spouse_holder = spouse_slab is not None and holder.lower().startswith(("spouse", "wife"))
        eff_slab = float(spouse_slab) if is_spouse_holder else self_slab
        fd_post_pct = round(gross_pct * (1.0 - eff_slab / 100.0), 2)

        diff_cons = round(arb_post_tax_after_ltcg - fd_post_pct, 2)
        diff_exempt = round(arb_post_tax_exempt - fd_post_pct, 2)
        extra_cons_rs = round(principal * max(0.0, diff_cons) / 100.0, 0)
        extra_exempt_rs = round(principal * max(0.0, diff_exempt) / 100.0, 0)

        p_lower = purpose.lower()
        is_emergency = "emergency" in p_lower or (cash_total <= emergency_min)
        is_loan_pool = ("loan" in p_lower or "prepay" in p_lower) and top_loan is not None and top_loan_rate > 7.5

        safeguard_amt = 0.0
        move_amt = 0.0
        if is_loan_pool:
            rec_kind = "PREPAY"
            recommendation = f"PREPAY {top_loan_name} ({top_loan_rate:.2f}%)"
            rationale = (
                f"FD earns {fd_post_pct:.2f}% post-tax vs {top_loan_rate:.2f}% guaranteed loan saving "
                f"(+Rs. {round(principal * max(0.0, top_loan_rate - fd_post_pct) / 100.0):,.0f}/yr)."
            )
            move_amt = principal
            shift_count += 1
            actionable_count += 1
            winner_label = f"PREPAY LOAN ({top_loan_rate:.2f}% > {fd_post_pct:.2f}% FD)"
        elif eff_slab <= 10.0 and gross_pct >= 6.0 and diff_cons <= 0.5:
            rec_kind = "KEEP"
            recommendation = "KEEP FD (Low-Slab PAN Advantage)"
            rationale = (
                f"{holder} at {eff_slab:.0f}% slab nets {fd_post_pct:.2f}% tax-free with 0 market volatility "
                f"(keep until {mat_dt.isoformat() if mat_dt else 'maturity'})."
            )
            safeguard_amt = principal
            keep_fd_rs += principal
            winner_label = f"KEEP FD ({fd_post_pct:.2f}% > {arb_post_tax_after_ltcg:.2f}% Arb)"
        elif is_emergency:
            rec_kind = "KEEP_SPLIT" if diff_cons > 0.5 else "KEEP"
            safeguard_amt = min(principal, rem_emergency_need)
            rem_emergency_need = max(0.0, rem_emergency_need - safeguard_amt)
            move_amt = max(0.0, principal - safeguard_amt)
            protected_emergency_rs += safeguard_amt
            if diff_cons > 0.5 and move_amt > 0:
                actionable_count += 1
                mv_cons = round(move_amt * max(0.0, diff_cons) / 100.0, 0)
                mv_ex = round(move_amt * max(0.0, diff_exempt) / 100.0, 0)
                recommendation = f"KEEP Rs. {safeguard_amt:,.0f} SAFE · MOVE Rs. {move_amt:,.0f} TO ARBITRAGE / LOAN"
                rationale = (
                    f"Lock Rs. {safeguard_amt:,.0f} in instant Liquid/FD buffer; excess Rs. {move_amt:,.0f} at {fd_post_pct:.2f}% "
                    f"earns +Rs. {mv_cons:,.0f} to +Rs. {mv_ex:,.0f}/yr in Direct Arbitrage MF ({arb_post_tax_after_ltcg:.2f}%–{arb_post_tax_exempt:.2f}%)"
                    + (f" or {top_loan_rate:.2f}% pre-paying {top_loan_name}." if top_loan and top_loan_rate > 7.5 else ".")
                )
                winner_label = "DIRECT ARBITRAGE MF / LIQUID MF ON EXCESS"
            elif diff_cons > 0.5:
                recommendation = "KEEP EMERGENCY (Instant FD / Liquid MF)"
                rationale = (
                    f"Core emergency reserve; keep instant liquidity. Any future excess earns "
                    f"+{diff_cons:.2f}% to +{diff_exempt:.2f}%/yr in Direct Arbitrage MF."
                )
                winner_label = "KEEP EMERGENCY BUFFER (INSTANT ACCESS)"
            else:
                recommendation = "KEEP EMERGENCY FD"
                rationale = "Matches post-tax cash return cleanly."
                winner_label = "KEEP EMERGENCY FD"
        elif diff_cons > 0.5:
            rec_kind = "SHIFT"
            if spouse_slab is not None and spouse_slab <= 10.0 and not is_spouse_holder:
                recommendation = "SHIFT ON MATURITY → Direct Arbitrage MF (or Spouse 0% PAN FD)"
            else:
                recommendation = "SHIFT ON MATURITY → Direct Arbitrage MF"
            ar_warn = " Disable Auto-Renew." if auto_renew.lower().startswith("y") else ""
            rationale = (
                f"FD nets {fd_post_pct:.2f}% at {eff_slab:.0f}% slab vs Direct Arbitrage "
                f"{arb_post_tax_after_ltcg:.2f}%–{arb_post_tax_exempt:.2f}% (+Rs. {extra_cons_rs:,.0f} to "
                f"+Rs. {extra_exempt_rs:,.0f}/yr).{ar_warn}"
            )
            move_amt = principal
            shift_count += 1
            actionable_count += 1
            winner_label = f"DIRECT ARBITRAGE MF ({arb_post_tax_after_ltcg:.2f}% > {fd_post_pct:.2f}% FD)"
        else:
            rec_kind = "KEEP"
            recommendation = "HOLD TO MATURITY / COMPARE DIRECT DEBT MF"
            rationale = f"Post-tax spread ({diff_cons:+.2f}%) is minor; wait for maturity."
            safeguard_amt = principal
            keep_fd_rs += principal
            winner_label = f"KEEP TO MATURITY ({fd_post_pct:.2f}%)"

        move_extra_cons_rs = round(move_amt * max(0.0, diff_cons) / 100.0, 0) if rec_kind != "KEEP" else 0.0
        move_extra_exempt_rs = round(move_amt * max(0.0, diff_exempt) / 100.0, 0) if rec_kind != "KEEP" else 0.0
        if move_amt > 0:
            actionable_move_rs += move_amt
            tot_move_extra_cons += move_extra_cons_rs
            tot_move_extra_exempt += move_extra_exempt_rs

        notes_sg: list[str] = []
        if principal > 500000:
            notes_sg.append(f"Exceeds Rs. 5L DICGC cover at {bank or 'bank'}")
        if auto_renew.lower().startswith("y"):
            notes_sg.append("Turn OFF Auto-Renew before maturity")
        if is_emergency:
            notes_sg.append("Keep emergency slice T+0 / T+1 accessible")
        elif days_left is not None and days_left > 0:
            notes_sg.append(f"Do not break early (wait {days_left}d)")

        tot_principal += principal
        weighted_gross_sum += principal * gross_pct
        weighted_post_sum += principal * fd_post_pct
        if rec_kind in ("SHIFT", "PREPAY"):
            tot_extra_cons += extra_cons_rs
            tot_extra_exempt += extra_exempt_rs

        rows.append({
            "fd_id": str(r.get("fd_id") or ""),
            "holder": holder,
            "bank": bank,
            "principal": principal,
            "gross_pct": round(gross_pct, 2),
            "eff_slab_pct": eff_slab,
            "post_tax_pct": fd_post_pct,
            "arb_ltcg_pct": arb_post_tax_after_ltcg,
            "arb_exempt_pct": arb_post_tax_exempt,
            "extra_cons_rs": extra_cons_rs,
            "extra_exempt_rs": extra_exempt_rs,
            "safeguard_amt": round(safeguard_amt, 0),
            "move_amt": round(move_amt, 0),
            "move_extra_cons_rs": move_extra_cons_rs,
            "move_extra_exempt_rs": move_extra_exempt_rs,
            "winner_label": winner_label,
            "safeguard_note": " · ".join(notes_sg) or "Standard safety OK",
            "maturity_date": mat_dt.isoformat() if mat_dt else "",
            "days_left": days_left,
            "auto_renew": auto_renew,
            "purpose": purpose,
            "rec_kind": rec_kind,
            "recommendation": recommendation,
            "rationale": rationale,
        })

    rows.sort(key=lambda x: (x["days_left"] if x["days_left"] is not None else 99999, -x["principal"]))
    w_gross = round(weighted_gross_sum / tot_principal, 2) if tot_principal > 0 else 0.0
    w_post = round(weighted_post_sum / tot_principal, 2) if tot_principal > 0 else 0.0
    winner_verdict = (
        f"Self {self_slab:.0f}% Slab: Shift excess above Emergency Buffer to Direct Arbitrage MF ({arb_post_tax_after_ltcg:.2f}%–{arb_post_tax_exempt:.2f}% net)"
        + (f" or Prepay {top_loan_name} ({top_loan_rate:.2f}%)" if top_loan and top_loan_rate > 7.5 else "")
        + (f" | Spouse {spouse_slab:.0f}% Slab: Keep existing 6%+ FDs until maturity (disable auto-renew)" if spouse_slab is not None and spouse_slab <= 10.0 else "")
    )
    safeguard_rules = [
        f"1. Emergency Floor Safeguard: Keep Rs. {emergency_min:,.0f} strictly in Instant Savings / Sweep FD or Overnight/Liquid MF (never lock in Equity MFs).",
        "2. DICGC Bank Insurance Limit (Rs. 5L/bank/PAN): Avoid keeping > Rs. 5L in non-SIB private banks; turn OFF Auto-Renew on maturing FDs.",
        f"3. Tax-Slab Split Rule: At {self_slab:.0f}% Self slab, FDs lose ~30% interest tax yearly — use Direct Arbitrage MF (equity LTCG taxed only on exit)"
        + (f" or prepay {top_loan_name} ({top_loan_rate:.2f}% risk-free)." if top_loan else ".")
        + (f" At {spouse_slab:.0f}% Spouse slab, holding 6.25%–6.45% SBI/Kotak FDs to maturity beats taxed debt." if spouse_slab is not None and spouse_slab <= 10.0 else ""),
        "4. Maturity Lock Safeguard: Never break FDs before maturity (avoids 0.5%–1.0% premature penalty); queue Arbitrage switches on exact maturity dates.",
    ]

    return {
        "arb_gross_pct": arb_gross_pct,
        "arb_post_tax_ltcg_pct": arb_post_tax_after_ltcg,
        "arb_post_tax_exempt_pct": arb_post_tax_exempt,
        "self_slab_pct": self_slab,
        "spouse_slab_pct": spouse_slab,
        "top_loan_name": top_loan_name if top_loan else "",
        "top_loan_rate": top_loan_rate,
        "total_principal": round(tot_principal, 0),
        "weighted_gross_pct": w_gross,
        "weighted_post_tax_pct": w_post,
        "total_extra_conservative_rs": round(tot_extra_cons, 0),
        "total_extra_exempt_rs": round(tot_extra_exempt, 0),
        "protected_emergency_rs": round(protected_emergency_rs, 0),
        "actionable_move_rs": round(actionable_move_rs, 0),
        "keep_fd_rs": round(keep_fd_rs, 0),
        "move_extra_cons_rs": round(tot_move_extra_cons, 0),
        "move_extra_exempt_rs": round(tot_move_extra_exempt, 0),
        "shift_count": shift_count,
        "actionable_count": actionable_count,
        "winner_verdict": winner_verdict,
        "safeguard_rules": safeguard_rules,
        "rows": rows,
    }


def _build_idle_liquidity_alerts(
    cash_total: float,
    emergency_min: float,
    purchases_24m_total: float,
    liabilities: list[dict],
) -> list[str]:
    """Flag excess cash/FDs beyond emergency + 24-month purchase needs when high-rate loans exist."""
    required_reserve = emergency_min + purchases_24m_total
    excess_cash = cash_total - required_reserve
    if excess_cash <= 0 or not liabilities:
        return []

    alerts = []
    for loan in liabilities:
        rate = float(loan.get("interest_rate_pct", 0))
        if rate <= 7.5:
            continue
        planned_part = float(loan.get("planned_part_payment", 0) or 0)
        part_pay = min(excess_cash, planned_part if planned_part > 0 else excess_cash)
        if part_pay > 0:
            annual_int_saved = part_pay * (rate / 100.0)
            alerts.append(
                f"  * [IDLE LIQUIDITY ALERT] Liquid Cash + FDs (Rs. {cash_total:,.0f}) exceed "
                f"emergency buffer (Rs. {emergency_min:,.0f}) + 24-mo planned purchases "
                f"(Rs. {purchases_24m_total:,.0f}) by Rs. {excess_cash:,.0f}. Part-paying "
                f"Rs. {part_pay:,.0f} toward {loan['lender']} (@ {rate:.2f}%) saves "
                f"~Rs. {annual_int_saved:,.0f}/yr risk-free."
            )
    return alerts


def _build_rebalance_window_alerts(
    ref_date: date,
    profile: dict,
    actual_eq_pct: float,
    target_eq_pct: float,
) -> list[str]:
    """Trigger the annual rebalance & tax-harvest window alert between Feb 1 and Mar 15."""
    in_window = (ref_date.month == 2) or (ref_date.month == 3 and ref_date.day <= 15)
    if not in_window:
        return []
    inv = profile.get("investor", {})
    ltcg_limit = float(inv.get("annual_ltcg_exempt_limit", 125000))
    already_used = max(0.0, float(inv.get("realized_ltcg_fy", 0)))
    rem_ltcg = max(0.0, ltcg_limit - already_used)
    drift = actual_eq_pct - target_eq_pct
    drift_note = (
        f"Equity overweight by +{drift:.1f}% ({actual_eq_pct:.1f}% vs {target_eq_pct:.0f}% target)"
        if drift > 2.0
        else f"Equity at {actual_eq_pct:.1f}% vs {target_eq_pct:.0f}% target"
    )
    return [
        f"  * [ANNUAL REBALANCE WINDOW (FEB 1 - MAR 15)] {drift_note}. "
        f"Execute tax-loss harvesting + up to Rs. {rem_ltcg:,.0f} remaining LTCG Regular->Direct MF switch before Mar 15."
    ]


def _build_fy_start_alerts(
    ref_date: date,
    profile: dict,
    other_assets: dict,
    years_to_retire: float,
) -> list[str]:
    """Emit start-of-financial-year reminders (April-May) for Corporate NPS & tax resets."""
    inv = profile.get("investor", {})
    corp_nps = profile.get("corporate_nps", {})
    reminder_months = corp_nps.get("fy_start_reminder_months") or [4, 5]
    if ref_date.month not in reminder_months:
        return []

    tax_regime = str(inv.get("tax_regime", "new")).lower()
    slab_pct = float(inv.get("tax_slab_pct", 30))
    govt = other_assets.get("fixed_income_govt", {})
    enrolled = bool(corp_nps.get("enrolled", False))
    nps_contrib = float(
        corp_nps.get("monthly_employer_contrib", 0)
        or govt.get("nps_monthly_contrib", 0)
        or 0
    )

    alerts: list[str] = []
    if not enrolled and nps_contrib <= 0 and years_to_retire > 0:
        max_pct = float(
            corp_nps.get("max_deductible_pct_new_regime", 14 if tax_regime == "new" else 10)
        )
        basic_m = float(corp_nps.get("basic_salary_monthly", 0) or 0)
        if basic_m > 0:
            max_m = basic_m * (max_pct / 100.0)
            tax_saved = max_m * 12.0 * (slab_pct / 100.0)
            cap_note = f"up to Rs. {max_m:,.0f}/mo ({max_pct:.0f}% Basic) -> saves ~Rs. {tax_saved:,.0f}/yr tax"
        else:
            cap_note = f"up to {max_pct:.0f}% of Basic+DA (saves ~{slab_pct:.0f}% upfront tax)"
        alerts.append(
            f"  * [FY START - CORPORATE NPS REMINDER] Enroll in employer Corporate NPS u/s 80CCD(2) "
            f"({cap_note} even in New Tax Regime; skip self Tier-I 80CCD(1B))."
        )

    ltcg_limit = float(inv.get("annual_ltcg_exempt_limit", 125000))
    alerts.append(
        f"  * [FY START - NEW TAX YEAR RESET] Fresh Rs. {ltcg_limit:,.0f} LTCG exemption active in both "
        f"Self & Spouse PANs; execute Regular->Direct MF switches, reset realized_ltcg_fy=0, and fund PPF/SSY before Apr 5."
    )
    return alerts


def _allocate_goal_sips(
    goals: list[dict], ref_date: date, surplus: float
) -> tuple[list[dict], float, float]:
    """Compute required SIPs and allocate monthly surplus strictly by goal priority rank."""
    sorted_goals = sorted(goals, key=lambda g: g.get("priority", 99))
    rows = []
    total_req_sip = 0.0
    for g in sorted_goals:
        yrs = max(0.0, g["target_year"] - ref_date.year)
        infl = g.get("inflation_pct", 7.0) / 100.0
        fv_target = g["target_amount_today"] * ((1 + infl) ** yrs)
        mix_label, exp_r = recommend_goal_mix(yrs)
        req_sip = required_monthly_sip(fv_target, g.get("assigned_corpus", 0), exp_r, yrs)
        total_req_sip += req_sip
        rows.append({
            "goal": g,
            "yrs": yrs,
            "fv_target": fv_target,
            "mix_label": mix_label,
            "req_sip": req_sip,
        })

    remaining = max(0.0, surplus)
    for row in rows:
        req = row["req_sip"]
        if req <= 0:
            alloc_sip = 0.0
            status = "Funded by Existing Corpus"
        else:
            raw_alloc = min(remaining, req)
            if raw_alloc >= 250.0:
                alloc_sip = round(raw_alloc / 500.0) * 500.0
                if alloc_sip > remaining:
                    alloc_sip = (remaining // 500.0) * 500.0
            elif raw_alloc > 0:
                alloc_sip = round(raw_alloc)
            else:
                alloc_sip = 0.0

            remaining = max(0.0, remaining - alloc_sip)
            target_rounded = round(req / 500.0) * 500.0 if req >= 250.0 else round(req)
            if alloc_sip >= target_rounded and alloc_sip > 0:
                status = f"Funded (Priority #{row['goal'].get('priority', 99)})"
            elif alloc_sip > 0:
                shortfall = max(0.0, req - alloc_sip)
                status = (
                    f"Partial (Priority #{row['goal'].get('priority', 99)}, "
                    f"gap Rs. {shortfall:,.0f}/mo)"
                )
            else:
                status = (
                    f"Deferred / Unfunded (Priority #{row['goal'].get('priority', 99)}, "
                    f"gap Rs. {req:,.0f}/mo)"
                )

        row["alloc_sip"] = alloc_sip
        row["status"] = status

    return rows, total_req_sip, remaining


def build_guidance_report(
    holdings: pd.DataFrame,
    fds: pd.DataFrame,
    profile: dict,
    other_assets: dict,
    ref_date: date,
    cadence: str = "all",
    fundamentals: dict[str, dict] | None = None,
) -> str:
    inv = profile.get("investor", {})
    age = compute_age(inv.get("dob", "1980-01-01"), ref_date)
    ret_age = inv.get("retirement_age", 60)
    years_to_retire = max(0.0, ret_age - age)
    surplus = float(inv.get("monthly_surplus", 0))
    emergency_min = float(inv.get("min_emergency_buffer", 1000000))
    ltcg_limit = float(inv.get("annual_ltcg_exempt_limit", 125000))
    slab_pct = float(inv.get("tax_slab_pct", 30))

    broker_val = holdings["current_value"].sum() if not holdings.empty else 0.0
    broker_inv = holdings["invested_value"].sum() if not holdings.empty else 0.0
    fd_total = fds["principal"].sum() if not fds.empty else 0.0
    spouse = profile.get("spouse", {})
    cash_total = (
        float(inv.get("liquid_cash_and_savings", 0))
        + float(spouse.get("liquid_cash_and_savings", 0))
        + fd_total
    )

    govt = other_assets.get("fixed_income_govt", {})
    govt_total = sum(
        float(govt.get(k, 0))
        for k in ["epf_balance", "ppf_balance", "nps_balance", "ssy_balance"]
    )

    re_list = other_assets.get("real_estate_and_land", [])
    re_invest_val = sum(float(x.get("current_est_value", 0)) for x in re_list if x.get("type") != "self_occupied")
    re_home_val = sum(float(x.get("current_est_value", 0)) for x in re_list if x.get("type") == "self_occupied")
    total_re_val = re_invest_val + re_home_val

    liabilities = profile.get("liabilities", [])
    total_debt = sum(float(l.get("outstanding_principal", 0)) for l in liabilities)

    investable_net_worth = broker_val + cash_total + govt_total + re_invest_val
    total_net_worth = investable_net_worth + re_home_val - total_debt

    by_class = holdings.groupby("asset_class")["current_value"].sum().to_dict() if not holdings.empty else {}
    by_class["Fixed Deposits & Cash"] = cash_total
    if govt_total > 0:
        by_class["EPF / PPF / NPS"] = govt_total
    if re_invest_val > 0:
        by_class["Investment Land / Property"] = re_invest_val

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

    lines = []
    lines.append("=" * 84)
    lines.append(f"PORTFOLIO & GOAL GUIDANCE REPORT | Date: {ref_date} | Age: {age:.1f} yrs (Retire @ {ret_age})")
    lines.append("=" * 84)

    lines.append("\n[1] CONSOLIDATED NET WORTH & ASSET ALLOCATION")
    if not holdings.empty and "price_source" in holdings.columns:
        live_count = int(holdings["price_source"].astype(str).str.startswith(("live:", "cache:")).sum())
        if live_count > 0:
            lines.append(
                f"  Valuation Basis                   : Market Refresh ({live_count}/{len(holdings)} live/cached, "
                f"{len(holdings) - live_count} export fallback)"
            )
    lines.append(f"  Broker Holdings (ICICI + Zerodha) : Rs. {broker_val:,.0f} (Invested: Rs. {broker_inv:,.0f})")
    lines.append(f"  Bank Fixed Deposits & Cash        : Rs. {cash_total:,.0f}")
    lines.append(f"  EPF / PPF / NPS                   : Rs. {govt_total:,.0f}")
    lines.append(f"  Investment Land / Real Estate     : Rs. {re_invest_val:,.0f}")
    lines.append(f"  Self-Occupied Home Value          : Rs. {re_home_val:,.0f}")
    lines.append(f"  Outstanding Loans                 : Rs. -{total_debt:,.0f}")
    lines.append("  ------------------------------------------------------------------")
    lines.append(f"  Investable Assets                 : Rs. {investable_net_worth:,.0f}")
    lines.append(f"  Total Net Worth (incl. Home-Debt) : Rs. {total_net_worth:,.0f}")
    lines.append(f"  Effective Equity Exposure         : {actual_eq_pct:.1f}% (Age-{int(age)} Target: ~{target_eq_pct:.0f}%)")

    lines.append("\n  Breakdown across Investable Buckets:")
    for k, v in sorted(by_class.items(), key=lambda x: -x[1]):
        pct = (v / investable_net_worth * 100.0) if investable_net_worth else 0
        lines.append(f"    - {k:<30}: Rs. {v:>11,.0f} ({pct:5.1f}%)")

    lines.append("\n[2] WHEN-NEEDED SMART ALERTS & TRIGGERS")
    alerts = []

    upcoming_24m = _upcoming_purchases(other_assets, ref_date, horizon_months=24.0)
    purchases_24m_total = sum(float(p.get("estimated_cost", 0)) for p, _, _ in upcoming_24m)

    alerts.extend(
        _build_fd_maturity_alerts(fds, ref_date, slab_pct, cash_total, emergency_min, liabilities)
    )
    alerts.extend(
        _build_idle_liquidity_alerts(cash_total, emergency_min, purchases_24m_total, liabilities)
    )

    if not holdings.empty:
        reg_mfs = holdings[holdings["plan_type"] == "Regular"]
        if not reg_mfs.empty:
            reg_val = reg_mfs["current_value"].sum()
            est_drag = reg_val * 0.009
            alerts.append(
                f"  * [REGULAR MF COMMISSION DRAG] Rs. {reg_val:,.0f} sits in {len(reg_mfs)} Regular MFs "
                f"(~Rs. {est_drag:,.0f}/yr trail fee). Switch loss funds immediately and up to "
                f"Rs. {ltcg_limit:,.0f} LTCG/yr into Zerodha Direct MFs tax-free."
            )

    for p, t_date, mos_left in upcoming_24m:
        alerts.append(
            f"  * [PURCHASE GLIDE ALERT - {mos_left:.1f} MOS] '{p['name']}' "
            f"(Rs. {p['estimated_cost']:,.0f} on {t_date}). Shift this amount into Arbitrage/Liquid fund now."
        )

    if total_net_worth > 0 and (total_re_val / total_net_worth) > 0.60:
        alerts.append(
            f"  * [ILLIQUIDITY CAP ALERT] Land/Real Estate is {total_re_val / total_net_worth * 100:.0f}% "
            f"of total net worth (> 60%). Keep 100% of new surplus in liquid financial assets."
        )

    alerts.extend(_build_rebalance_window_alerts(ref_date, profile, actual_eq_pct, target_eq_pct))
    alerts.extend(_build_fy_start_alerts(ref_date, profile, other_assets, years_to_retire))

    if not alerts:
        alerts.append("  * All thresholds normal. Continue automated monthly SIP deployment.")
    lines.extend(alerts)

    if cadence in ("weekly", "all"):
        lines.append("\n[3] WEEKLY ACTION CHECKLIST (PORTFOLIO HYGIENE)")
        if not holdings.empty:
            grouped = holdings.groupby("symbol").agg(
                brokers=("broker", lambda x: "+".join(sorted(set(x)))),
                val=("current_value", "sum"),
                pnl=("unrealized_pnl", "sum"),
                asset=("asset_class", "first"),
            ).reset_index()

            fund_map = fundamentals or {}
            dups = grouped[grouped["brokers"].str.contains(r"\+")]
            lines.append(f"  - Duplicate Holdings Across Brokers ({len(dups)}): " + (
                ", ".join(dups["symbol"].tolist()) if not dups.empty else "None"
            ))
            if fund_map and not dups.empty:
                for _, r in dups.iterrows():
                    sig = assess_stock_signal(fund_map.get(r["symbol"]), is_loss=(r["pnl"] < 0), is_micro=(r["val"] < 25000))
                    lines.append(
                        f"      * {r['symbol']:<12} | Val: Rs. {r['val']:>9,.0f} | [{sig['verdict']}] {sig['summary']}"
                    )

            micro_all = grouped[(grouped["asset"] == "Direct Equity") & (grouped["val"] < 25000)]
            tail_loss = micro_all[micro_all["pnl"] < 0]
            micro_non_loss = micro_all[micro_all["pnl"] >= 0]

            lines.append(f"  - Loss-Making Tail Stocks < Rs. 25k ({len(tail_loss)} candidates for tax-loss harvesting before Mar 31):")
            for _, r in tail_loss.sort_values("pnl").head(18).iterrows():
                base = (
                    f"      * {r['symbol']:<12} | Val: Rs. {r['val']:>8,.0f} | "
                    f"Unrealized Loss: Rs. {r['pnl']:>9,.0f} ({r['brokers']})"
                )
                if fund_map:
                    sig = assess_stock_signal(fund_map.get(r["symbol"]), is_loss=True, is_micro=True)
                    base += f" -> [{sig['verdict']}] {sig['summary']}"
                lines.append(base)

            lines.append(f"  - Other Micro-Positions < Rs. 25k ({len(micro_non_loss)} candidates for clutter pruning/consolidation):")
            for _, r in micro_non_loss.sort_values("val").head(12).iterrows():
                base = (
                    f"      * {r['symbol']:<12} | Val: Rs. {r['val']:>8,.0f} | "
                    f"Unrealized P&L: Rs. {r['pnl']:>9,.0f} ({r['brokers']})"
                )
                if fund_map:
                    sig = assess_stock_signal(fund_map.get(r["symbol"]), is_loss=False, is_micro=True)
                    base += f" -> [{sig['verdict']}] {sig['summary']}"
                lines.append(base)

            concentrated = grouped[(grouped["asset"] == "Direct Equity") & (grouped["val"] > 0.08 * investable_net_worth)]
            if not concentrated.empty:
                for _, r in concentrated.iterrows():
                    lines.append(
                        f"  - [CONCENTRATION ALERT] {r['symbol']} exceeds 8% of investable assets (Rs. {r['val']:,.0f})."
                    )

    if cadence in ("monthly", "all"):
        lines.append(f"\n[4] MONTHLY SURPLUS DEPLOYMENT PLAN (Budget: Rs. {surplus:,.0f}/month)")
        allocations, total_req_sip, unallocated = _allocate_goal_sips(
            profile.get("goals", []), ref_date, surplus
        )
        if total_req_sip > surplus:
            lines.append(
                f"  * [FUNDING GAP ALERT] Total required SIP (Rs. {total_req_sip:,.0f}/mo) exceeds "
                f"monthly surplus (Rs. {surplus:,.0f}/mo) by Rs. {total_req_sip - surplus:,.0f}/mo. "
                f"Prioritizing by goal rank."
            )
        for row in allocations:
            g = row["goal"]
            lines.append(f"  - {g['label']} (Target {g['target_year']}, {row['yrs']:.0f} yrs) [{row['status']}]:")
            lines.append(f"      Inflated Target: Rs. {row['fv_target']:,.0f} | Assigned Corpus: Rs. {g.get('assigned_corpus', 0):,.0f}")
            lines.append(f"      Recommended Mix: {row['mix_label']}")
            lines.append(
                f"      Suggested Monthly SIP (Zerodha Direct): Rs. {row['alloc_sip']:,.0f}/mo "
                f"(Required: Rs. {row['req_sip']:,.0f}/mo)"
            )
        if unallocated > 0:
            lines.append(f"  - Unallocated Surplus: Rs. {unallocated:,.0f}/mo (assign to goal acceleration or debt prepayment).")

    if cadence in ("yearly", "all"):
        lines.append("\n[5] YEARLY TAX & GLIDE-PATH CHECKLIST (BEFORE MARCH 31)")
        lines.append(f"  - Harvest up to Rs. {ltcg_limit:,.0f} in tax-free Equity LTCG from ICICI Regular MFs -> Zerodha Direct MFs.")
        if not holdings.empty:
            loss_mfs = holdings[(holdings["plan_type"] == "Regular") & (holdings["unrealized_pnl"] < 0)]
            for _, r in loss_mfs.iterrows():
                lines.append(
                    f"  - Immediate Tax-Free Exit: {r['name']} (Val: Rs. {r['current_value']:,.0f}, "
                    f"Loss: Rs. {r['unrealized_pnl']:,.0f}) -> Move to Zerodha Direct."
                )
        lines.append(
            f"  - Glide-Path Check: At age {ret_age - lead_yrs} (in {max(0, ret_age - lead_yrs - age):.1f} yrs), "
            f"begin shifting 5%/yr from Equity to Debt."
        )
        corp_nps = profile.get("corporate_nps", {})
        if not corp_nps.get("enrolled", False) and years_to_retire > 0:
            lines.append(
                f"  - Every April 1 (FY Start): Declare Corporate NPS u/s 80CCD(2) with HR/payroll "
                f"(up to {corp_nps.get('max_deductible_pct_new_regime', 14)}% of Basic+DA tax-free in New Regime)."
            )

    lines.append("=" * 84)
    return "\n".join(lines)
