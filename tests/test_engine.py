from datetime import date
import unittest

import pandas as pd

from src.analytics.engine import build_guidance_report, recommend_goal_mix


def _base_profile(**investor_overrides):
    investor = {
        "dob": "1986-01-01",
        "retirement_age": 60,
        "glide_path_lead_years": 5,
        "monthly_surplus": 100000,
        "tax_slab_pct": 30,
        "annual_ltcg_exempt_limit": 125000,
        "min_emergency_buffer": 1000000,
        "liquid_cash_and_savings": 0,
    }
    investor.update(investor_overrides)
    return {
        "investor": investor,
        "goals": [],
        "liabilities": [],
    }


class EngineSpecAlignmentTests(unittest.TestCase):
    def test_goal_mix_brackets_match_spec(self):
        self.assertIn("100% Liquid", recommend_goal_mix(2)[0])
        self.assertIn("65% Aggressive Hybrid + 35% Corporate Bond/Debt", recommend_goal_mix(4)[0])
        self.assertIn("85% Flexi/Multi-Cap Equity", recommend_goal_mix(7)[0])
        self.assertIn("95% Equity", recommend_goal_mix(12)[0])

    def test_fd_maturity_window_is_30_days_and_checks_emergency_buffer(self):
        ref = date(2026, 12, 15)
        fds = pd.DataFrame([
            {
                "fd_id": "FD_20D",
                "bank": "HDFC",
                "principal": 500000,
                "interest_rate": 7.0,
                "maturity_date": pd.Timestamp("2027-01-04"),
                "auto_renew": "No",
            },
            {
                "fd_id": "FD_35D",
                "bank": "SBI",
                "principal": 1000000,
                "interest_rate": 7.0,
                "maturity_date": pd.Timestamp("2027-01-19"),
                "auto_renew": "No",
            },
        ])
        profile = _base_profile()
        profile["liabilities"] = [
            {"lender": "HDFC Home Loan", "outstanding_principal": 2000000, "interest_rate_pct": 8.5}
        ]
        report = build_guidance_report(pd.DataFrame(), fds, profile, {}, ref, cadence="weekly")
        self.assertIn("FD MATURITY ALERT - 20 DAYS", report)
        self.assertIn("Emergency reserve funded; prepay HDFC Home Loan", report)
        self.assertNotIn("FD_35D", report)

    def test_idle_liquidity_subtracts_18m_planned_purchases(self):
        ref = date(2026, 12, 15)
        fds = pd.DataFrame([
            {
                "fd_id": "FD1",
                "bank": "ICICI",
                "principal": 2000000,
                "interest_rate": 7.0,
                "maturity_date": pd.Timestamp("2028-01-01"),
                "auto_renew": "No",
            }
        ])
        profile = _base_profile(min_emergency_buffer=1000000, liquid_cash_and_savings=0)
        profile["liabilities"] = [
            {
                "lender": "HDFC Home Loan",
                "outstanding_principal": 3000000,
                "interest_rate_pct": 8.5,
                "planned_part_payment": 1000000,
            }
        ]
        # 22-month purchase of 12L (within T-24 window) + 10L emergency buffer = 22L > 20L cash_total -> no idle alert
        other_assets = {
            "planned_purchases": [
                {"name": "Car", "target_date": "2028-10-01", "estimated_cost": 1200000}
            ]
        }
        report_tight = build_guidance_report(pd.DataFrame(), fds, profile, other_assets, ref, cadence="weekly")
        self.assertNotIn("IDLE LIQUIDITY ALERT", report_tight)
        self.assertIn("PURCHASE GLIDE ALERT", report_tight)

        # Reduce purchase to 5L -> 15L required < 20L -> excess 5L triggers alert capped at 5L
        other_assets["planned_purchases"][0]["estimated_cost"] = 500000
        report_idle = build_guidance_report(pd.DataFrame(), fds, profile, other_assets, ref, cadence="weekly")
        self.assertIn("IDLE LIQUIDITY ALERT", report_idle)
        self.assertIn("24-mo planned purchases", report_idle)
        self.assertIn("Part-paying Rs. 500,000", report_idle)

    def test_illiquidity_cap_uses_60_pct_of_total_net_worth(self):
        ref = date(2026, 12, 15)
        profile = _base_profile(liquid_cash_and_savings=4000000)
        # 60% exactly -> should not trigger (> 60%)
        other_exact = {
            "real_estate_and_land": [
                {"name": "Home", "type": "self_occupied", "current_est_value": 6000000}
            ]
        }
        report_exact = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, other_exact, ref)
        self.assertNotIn("ILLIQUIDITY CAP ALERT", report_exact)

        # 70% (> 60%) -> should trigger
        other_high = {
            "real_estate_and_land": [
                {"name": "Plot", "type": "investment_land", "current_est_value": 7000000}
            ]
        }
        profile_low_cash = _base_profile(liquid_cash_and_savings=3000000)
        report_high = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile_low_cash, other_high, ref)
        self.assertIn("ILLIQUIDITY CAP ALERT", report_high)

    def test_monthly_funding_gap_prioritizes_by_goal_rank(self):
        ref = date(2026, 12, 15)
        profile = _base_profile(monthly_surplus=50000)
        profile["goals"] = [
            {
                "id": "g2",
                "label": "Low Priority Goal",
                "target_year": 2036,
                "target_amount_today": 10000000,
                "inflation_pct": 6.0,
                "priority": 2,
                "assigned_corpus": 0,
            },
            {
                "id": "g1",
                "label": "High Priority Goal",
                "target_year": 2031,
                "target_amount_today": 2500000,
                "inflation_pct": 6.0,
                "priority": 1,
                "assigned_corpus": 0,
            },
        ]
        report = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, ref, cadence="monthly")
        self.assertIn("FUNDING GAP ALERT", report)
        # Priority 1 gets funded first; Priority 2 gets remainder (partial or deferred)
        self.assertLess(report.index("High Priority Goal"), report.index("Low Priority Goal"))
        self.assertIn("Funded (Priority #1)", report)

    def test_stock_clutter_flags_both_loss_and_non_loss_micro_positions(self):
        ref = date(2026, 12, 15)
        holdings = pd.DataFrame([
            {
                "broker": "Zerodha",
                "symbol": "TINYLOSS",
                "name": "TINYLOSS",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "current_value": 12000.0,
                "invested_value": 18000.0,
                "unrealized_pnl": -6000.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "TINYGAIN",
                "name": "TINYGAIN",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "current_value": 15000.0,
                "invested_value": 10000.0,
                "unrealized_pnl": 5000.0,
            },
        ])
        report = build_guidance_report(holdings, pd.DataFrame(), _base_profile(), {}, ref, cadence="weekly")
        self.assertIn("Loss-Making Tail Stocks < Rs. 25k (1", report)
        self.assertIn("TINYLOSS", report)
        self.assertIn("Other Micro-Positions < Rs. 25k (1", report)
        self.assertIn("TINYGAIN", report)

    def test_retirement_glide_path_clamps_to_35_to_80(self):
        ref = date(2026, 12, 15)
        # Age ~16 -> 100 - 16 = 84 -> clamped to 80
        young = build_guidance_report(pd.DataFrame(), pd.DataFrame(), _base_profile(dob="2010-12-15"), {}, ref)
        self.assertIn("Target: ~80%", young)

        # Age 58 (2 yrs to retire @ 60, within 5-yr lead): pre_glide at 55 is 45%, minus 3*5% = 30% -> clamped to 35%
        near_ret = build_guidance_report(pd.DataFrame(), pd.DataFrame(), _base_profile(dob="1968-12-15"), {}, ref)
        self.assertIn("Target: ~35%", near_ret)

    def test_fy_start_corporate_nps_alert_fires_in_april_and_hides_when_enrolled(self):
        profile = _base_profile(tax_regime="new", tax_slab_pct=30)
        profile["corporate_nps"] = {
            "enrolled": False,
            "monthly_employer_contrib": 0,
            "basic_salary_monthly": 100000,
            "max_deductible_pct_new_regime": 14,
            "fy_start_reminder_months": [4, 5],
        }
        apr_report = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, date(2027, 4, 5))
        self.assertIn("FY START - CORPORATE NPS REMINDER", apr_report)
        self.assertIn("Rs. 14,000/mo", apr_report)
        self.assertIn("Rs. 50,400/yr tax", apr_report)
        self.assertIn("FY START - NEW TAX YEAR RESET", apr_report)

        # Quiet in [2] outside April-May, but still reminded in [5] Yearly checklist
        dec_report = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, date(2026, 12, 16))
        self.assertNotIn("FY START - CORPORATE NPS REMINDER", dec_report)
        self.assertIn("Every April 1 (FY Start): Declare Corporate NPS", dec_report)

        # Suppressed once enrolled
        profile["corporate_nps"]["enrolled"] = True
        enrolled_apr = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, date(2027, 4, 5))
        self.assertNotIn("FY START - CORPORATE NPS REMINDER", enrolled_apr)

    def test_feb_mar_annual_rebalance_window_alert(self):
        profile = _base_profile()
        feb_report = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, date(2027, 2, 15))
        self.assertIn("ANNUAL REBALANCE WINDOW (FEB 1 - MAR 15)", feb_report)
        mar_report = build_guidance_report(pd.DataFrame(), pd.DataFrame(), profile, {}, date(2027, 3, 20))
        self.assertNotIn("ANNUAL REBALANCE WINDOW (FEB 1 - MAR 15)", mar_report)

    def test_analyze_fd_vs_mf_compares_post_tax_yields_and_pan_slabs(self):
        from src.analytics.engine import analyze_fd_vs_mf

        profile = _base_profile(tax_slab_pct=30)
        profile["spouse"] = {"tax_slab_pct": 0}
        profile["liabilities"] = [{"lender": "HDFC Home Loan", "interest_rate_pct": 8.5}]
        fds = pd.DataFrame([
            {"fd_id": "FD1", "holder": "Self", "bank": "HDFC", "principal": 1000000.0, "interest_rate": 7.1, "maturity_date": pd.Timestamp("2027-01-10"), "auto_renew": "No", "purpose": "Emergency Buffer"},
            {"fd_id": "FD2", "holder": "Self", "bank": "ICICI", "principal": 1800000.0, "interest_rate": 7.0, "maturity_date": pd.Timestamp("2027-03-15"), "auto_renew": "No", "purpose": "Home Loan Prepayment Pool"},
            {"fd_id": "FD3", "holder": "Self", "bank": "SBI", "principal": 500000.0, "interest_rate": 6.85, "maturity_date": pd.Timestamp("2027-06-20"), "auto_renew": "Yes", "purpose": "Child College Reserve"},
            {"fd_id": "FD4", "holder": "Spouse", "bank": "SBI", "principal": 400000.0, "interest_rate": 7.1, "maturity_date": pd.Timestamp("2027-07-01"), "auto_renew": "No", "purpose": "Reserve"},
        ])
        res = analyze_fd_vs_mf(fds, profile, date(2026, 12, 17), cash_total=3700000.0, emergency_min=1000000.0)
        by_id = {r["fd_id"]: r for r in res["rows"]}
        self.assertEqual(by_id["FD1"]["rec_kind"], "KEEP_SPLIT")
        self.assertAlmostEqual(by_id["FD1"]["post_tax_pct"], 4.97, places=2)
        self.assertEqual(by_id["FD2"]["rec_kind"], "PREPAY")
        self.assertIn("PREPAY", by_id["FD2"]["recommendation"])
        self.assertEqual(by_id["FD3"]["rec_kind"], "SHIFT")
        self.assertIn("Disable Auto-Renew", by_id["FD3"]["rationale"])
        self.assertEqual(by_id["FD4"]["rec_kind"], "KEEP")
        self.assertAlmostEqual(by_id["FD4"]["post_tax_pct"], 7.1, places=2)
        self.assertEqual(res["shift_count"], 2)
        self.assertEqual(by_id["FD1"]["safeguard_amt"], 1000000.0)
        self.assertEqual(by_id["FD1"]["move_amt"], 0.0)
        self.assertGreaterEqual(len(res["safeguard_rules"]), 4)


if __name__ == "__main__":
    unittest.main()
