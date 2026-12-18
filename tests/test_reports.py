from datetime import date
import os
import tempfile
import unittest

import pandas as pd

from src.analytics.reports import (
    archive_old_reports,
    plan_cross_account_exits,
    plan_mf_switches,
    write_all_reports,
)


def _sample_profile():
    return {
        "investor": {
            "dob": "1985-06-15",
            "retirement_age": 60,
            "glide_path_lead_years": 5,
            "monthly_surplus": 100000,
            "tax_slab_pct": 30,
            "annual_ltcg_exempt_limit": 125000,
            "min_emergency_buffer": 1000000,
            "liquid_cash_and_savings": 0,
        },
        "broker_tax_buckets": {
            "ICICI Direct": "Self (Primary PAN)",
            "Zerodha": "Spouse (Wife PAN - Separate Tax Bucket)",
        },
        "goals": [
            {
                "id": "child_1",
                "label": "Child 1 Undergrad",
                "target_year": 2031,
                "target_amount_today": 2000000,
                "inflation_pct": 8.0,
                "priority": 1,
                "assigned_corpus": 500000,
            }
        ],
        "liabilities": [],
    }


class SplitReportsTests(unittest.TestCase):
    def test_cross_account_exit_plan_suggests_exact_shares_and_tax_bucket(self):
        holdings = pd.DataFrame([
            # Weak/neutral stock with loss in Zerodha (Spouse)
            {
                "broker": "ICICI Direct",
                "symbol": "IRFC",
                "name": "IRFC",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 450.0,
                "avg_price": 35.0,
                "current_price": 78.0,
                "invested_value": 15750.0,
                "current_value": 35100.0,
                "unrealized_pnl": 19350.0,
            },
            {
                "broker": "Zerodha",
                "symbol": "IRFC",
                "name": "IRFC",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 590.0,
                "avg_price": 92.0,
                "current_price": 78.0,
                "invested_value": 54280.0,
                "current_value": 46020.0,
                "unrealized_pnl": -8260.0,
            },
            # Strong stock with small Self stub and large low-cost Spouse core
            {
                "broker": "ICICI Direct",
                "symbol": "LTF",
                "name": "LTF",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 50.0,
                "avg_price": 150.0,
                "current_price": 267.0,
                "invested_value": 7500.0,
                "current_value": 13350.0,
                "unrealized_pnl": 5850.0,
            },
            {
                "broker": "Zerodha",
                "symbol": "LTF",
                "name": "LTF",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 500.0,
                "avg_price": 76.0,
                "current_price": 267.0,
                "invested_value": 38000.0,
                "current_value": 133500.0,
                "unrealized_pnl": 95500.0,
            },
        ])
        fundamentals = {
            "IRFC": {"pe": 13.9, "sector_pe": 13.9, "fii_pct": 1.1, "dii_pct": 4.0, "pct_from_52w_high": -43.0},
            "LTF": {"pe": 19.5, "sector_pe": 19.5, "fii_pct": 10.0, "dii_pct": 13.2, "fii_qoq_pp": 0.5, "pct_from_52w_high": -21.0},
        }
        plans = {p["symbol"]: p for p in plan_cross_account_exits(holdings, fundamentals, _sample_profile())}
        self.assertEqual(plans["IRFC"]["action"], "EXIT SPOUSE LOSS LEG")
        self.assertEqual(plans["IRFC"]["sell_qty"], 590)
        self.assertEqual(plans["IRFC"]["part_qty"], 295)
        self.assertEqual(plans["LTF"]["action"], "EXIT SELF STUB (OPTIONAL)")
        self.assertEqual(plans["LTF"]["sell_qty"], 50)

    def test_mf_switch_planner_respects_ltcg_limit_and_debt_tax(self):
        holdings = pd.DataFrame([
            {
                "broker": "ICICI Direct",
                "symbol": "KOTAK GOLD",
                "name": "Kotak Gold Silver Passive FOF - Regular",
                "asset_class": "Gold & Silver",
                "plan_type": "Regular",
                "qty": 1000.0,
                "avg_price": 14.0,
                "current_price": 11.0,
                "invested_value": 14000.0,
                "current_value": 11000.0,
                "unrealized_pnl": -3000.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "FRANKLIN MM",
                "name": "Franklin India Money Market Fund-Growth",
                "asset_class": "Debt MF",
                "plan_type": "Regular",
                "qty": 1000.0,
                "avg_price": 40.0,
                "current_price": 55.0,
                "invested_value": 40000.0,
                "current_value": 55000.0,
                "unrealized_pnl": 15000.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "AXIS LARGE CAP",
                "name": "AXIS LARGE CAP FUND - Growth",
                "asset_class": "Equity MF",
                "plan_type": "Regular",
                "qty": 10000.0,
                "avg_price": 40.0,
                "current_price": 65.0,
                "invested_value": 400000.0,
                "current_value": 650000.0,
                "unrealized_pnl": 250000.0,
            },
        ])
        plan = plan_mf_switches(holdings, _sample_profile())
        self.assertEqual(len(plan["loss_exits"]), 1)
        self.assertEqual(len(plan["debt_regular"]), 1)
        self.assertAlmostEqual(plan["ltcg_used"], 125000.0, places=0)
        # Gain per unit is 25, so 125000 / 25 = 5000 units
        self.assertAlmostEqual(plan["equity_switches"][0]["switch_units"], 5000.0, places=2)

    def test_write_all_reports_creates_three_separate_files(self):
        holdings = pd.DataFrame([
            {
                "broker": "ICICI Direct",
                "symbol": "BAJAJELEC",
                "name": "BAJAJELEC",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 90.0,
                "avg_price": 550.0,
                "current_price": 265.0,
                "invested_value": 49500.0,
                "current_value": 23850.0,
                "unrealized_pnl": -25650.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "SANSERA",
                "name": "SANSERA",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 66.0,
                "avg_price": 2196.0,
                "current_price": 5362.0,
                "invested_value": 144936.0,
                "current_value": 353892.0,
                "unrealized_pnl": 208956.0,
            },
            {
                "broker": "Zerodha",
                "symbol": "DSP HYBRID",
                "name": "DSP AGGRESSIVE HYBRID FUND - DIRECT PLAN",
                "asset_class": "Hybrid MF",
                "plan_type": "Direct",
                "qty": 1000.0,
                "avg_price": 60.0,
                "current_price": 75.0,
                "invested_value": 60000.0,
                "current_value": 75000.0,
                "unrealized_pnl": 15000.0,
            },
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            res = write_all_reports(
                tmpdir,
                holdings,
                pd.DataFrame(),
                _sample_profile(),
                {},
                date(2026, 12, 15),
                cadence="all",
                fundamentals={
                    "BAJAJELEC": {"eps_negative": True, "pct_from_52w_high": -46.0},
                    "SANSERA": {"pe": 85.7, "sector_pe": 80.4, "pct_from_52w_high": -1.0},
                },
            )
            self.assertTrue(os.path.exists(res["summary_path"]))
            self.assertTrue(os.path.exists(res["stocks_path"]))
            self.assertTrue(os.path.exists(res["mf_path"]))
            self.assertTrue(res["summary_path"].endswith(".md"))
            self.assertTrue(res["stocks_path"].endswith(".md"))
            self.assertTrue(res["mf_path"].endswith(".md"))
            self.assertIn("| :--- |", res["summary_text"])
            self.assertIn("| :--- |", res["stocks_text"])
            self.assertIn("| :--- |", res["mf_text"])
            self.assertIn("Separate Tax Bucket", res["summary_text"])
            self.assertIn("HARVEST / EXIT (Weak)", res["stocks_text"])
            self.assertIn("PART-TRIM 17", res["stocks_text"])
            self.assertIn("CONCENTRATION ALERT (> 8%)", res["stocks_text"])
            self.assertIn("Pre-Exit AI Verification Prompts (IPS [1.3.D]", res["stocks_text"])
            self.assertIn("Tax-Saving Playbook (Self & Spouse PAN)", res["mf_text"])

            # Verify archive_old_reports moves prior dates but preserves today's reports
            old_file = os.path.join(tmpdir, "2026-12-14_guidance_plan.md")
            with open(old_file, "w", encoding="utf-8") as f:
                f.write("old")
            moved = archive_old_reports(tmpdir, date(2026, 12, 15))
            self.assertEqual(len(moved), 1)
            self.assertFalse(os.path.exists(old_file))
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "archive", "2026-12-14_guidance_plan.md")))
            self.assertTrue(os.path.exists(res["summary_path"]))

    def test_generic_single_user_without_spouse_or_children(self):
        single_profile = {
            "investor": {
                "dob": "1990-05-10",
                "retirement_age": 60,
                "glide_path_lead_years": 5,
                "monthly_surplus": 60000,
                "tax_slab_pct": 30,
                "annual_ltcg_exempt_limit": 125000,
                "min_emergency_buffer": 600000,
                "liquid_cash_and_savings": 400000,
            },
            "goals": [
                {
                    "id": "home",
                    "label": "Home Downpayment",
                    "target_year": 2030,
                    "target_amount_today": 1500000,
                    "inflation_pct": 7.0,
                    "priority": 1,
                    "assigned_corpus": 300000,
                }
            ],
            "liabilities": [],
        }
        holdings = pd.DataFrame([
            {
                "broker": "Zerodha",
                "symbol": "INFY",
                "name": "INFY",
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 50.0,
                "avg_price": 1400.0,
                "current_price": 1700.0,
                "invested_value": 70000.0,
                "current_value": 85000.0,
                "unrealized_pnl": 15000.0,
            }
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            res = write_all_reports(
                tmpdir,
                holdings,
                pd.DataFrame(),
                single_profile,
                {},
                date(2026, 12, 15),
                cadence="all",
                fundamentals={"INFY": {"pe": 25.0, "sector_pe": 28.0, "pct_from_52w_high": -8.0}},
            )
            self.assertNotIn("Wife", res["summary_text"])
            self.assertNotIn("Wife", res["stocks_text"])
            self.assertNotIn("Wife", res["mf_text"])
            self.assertNotIn("Minor Clubbing", res["mf_text"])
            self.assertIn("Self (Primary PAN)", res["stocks_text"])
            self.assertIn("Tax-Saving Playbook (Direct MFs & Arbitrage)", res["mf_text"])

    def test_multi_zerodha_holdings_loader_with_profile_map(self):
        from src.ingest.loaders import load_zerodha_holdings

        with tempfile.TemporaryDirectory() as tmpdir:
            df1 = pd.DataFrame([
                {
                    "Symbol": "INFY",
                    "ISIN": "INE009A01021",
                    "Quantity Available": 10,
                    "Average Price": 1400.0,
                    "Previous Closing Price": 1700.0,
                    "Unrealized P&L": 3000.0,
                }
            ])
            df2 = pd.DataFrame([
                {
                    "Symbol": "TCS",
                    "ISIN": "INE467B01029",
                    "Quantity Available": 5,
                    "Average Price": 3500.0,
                    "Previous Closing Price": 3900.0,
                    "Unrealized P&L": 2000.0,
                }
            ])
            with pd.ExcelWriter(os.path.join(tmpdir, "holdings-SELF01.xlsx"), engine="openpyxl") as w:
                df1.to_excel(w, sheet_name="Equity", index=False, startrow=22)
            with pd.ExcelWriter(os.path.join(tmpdir, "holdings-SPOUSE02.xlsx"), engine="openpyxl") as w:
                df2.to_excel(w, sheet_name="Equity", index=False, startrow=22)

            profile = {
                "broker_tax_buckets": {
                    "Zerodha (SELF01)": "Self (Primary PAN)",
                    "Zerodha (SPOUSE02)": "Spouse (Spouse PAN - Separate Tax Bucket)",
                }
            }
            loaded = load_zerodha_holdings(tmpdir, profile=profile)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(set(loaded["broker"].tolist()), {"Zerodha (SELF01)", "Zerodha (SPOUSE02)"})

    def test_stocks_section_order_priority_sorting_and_ai_verdict_gist(self):
        from src.analytics.reports import build_stocks_data, build_stocks_report

        holdings = pd.DataFrame([
            # Cross-account stock (should move to Section D low priority)
            {"broker": "ICICI Direct", "symbol": "DUPSTK", "name": "DUPSTK", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 5.0, "avg_price": 100.0, "current_price": 120.0, "invested_value": 500.0, "current_value": 600.0, "unrealized_pnl": 100.0},
            {"broker": "Zerodha", "symbol": "DUPSTK", "name": "DUPSTK", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 50.0, "avg_price": 100.0, "current_price": 120.0, "invested_value": 5000.0, "current_value": 6000.0, "unrealized_pnl": 1000.0},
            # Loss tails (< 25k, loss): 1 strong HOLD, 1 borderline HOLD, 1 TRIM, 1 SELL
            {"broker": "ICICI Direct", "symbol": "SAFEHOLD", "name": "SAFEHOLD", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 900.0, "invested_value": 10000.0, "current_value": 9000.0, "unrealized_pnl": -1000.0},
            {"broker": "ICICI Direct", "symbol": "RISK_HOLD", "name": "RISK_HOLD", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 900.0, "invested_value": 10000.0, "current_value": 9000.0, "unrealized_pnl": -1000.0},
            {"broker": "ICICI Direct", "symbol": "TRIMMED", "name": "TRIMMED", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 800.0, "invested_value": 10000.0, "current_value": 8000.0, "unrealized_pnl": -2000.0},
            {"broker": "ICICI Direct", "symbol": "WEAKSELL", "name": "WEAKSELL", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 500.0, "invested_value": 10000.0, "current_value": 5000.0, "unrealized_pnl": -5000.0},
            # Non-loss micro (< 25k, gain): HOLD listed first in raw DF, SELL second -> sorted SELL first
            {"broker": "Zerodha", "symbol": "MICROHOLD", "name": "MICROHOLD", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 1200.0, "invested_value": 10000.0, "current_value": 12000.0, "unrealized_pnl": 2000.0},
            {"broker": "ICICI Direct", "symbol": "MICROWK", "name": "MICROWK", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 10.0, "avg_price": 1000.0, "current_price": 1100.0, "invested_value": 10000.0, "current_value": 11000.0, "unrealized_pnl": 1000.0},
            # Core (>= 25k): HOLD big stock listed first, SELL smaller core stock later -> sorted SELL first
            {"broker": "Zerodha", "symbol": "COREHOLD", "name": "COREHOLD", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 100.0, "avg_price": 1000.0, "current_price": 1500.0, "invested_value": 100000.0, "current_value": 150000.0, "unrealized_pnl": 50000.0},
            {"broker": "ICICI Direct", "symbol": "CORESELL", "name": "CORESELL", "asset_class": "Direct Equity", "plan_type": "N/A", "qty": 50.0, "avg_price": 1000.0, "current_price": 600.0, "invested_value": 50000.0, "current_value": 30000.0, "unrealized_pnl": -20000.0},
        ])
        fundamentals = {
            "SAFEHOLD": {"pe": 20, "sector_pe": 25, "fii_pct": 20, "dii_pct": 20, "fii_qoq_pp": 0.5, "delivery_pct": 55, "promoter_pct": 60, "pct_vs_200dma": 5.0},
            "RISK_HOLD": {"pe": 20, "sector_pe": 25, "fii_pct": 16, "dii_pct": 4, "fii_qoq_pp": -0.2, "pct_vs_200dma": -8.0},
            "TRIMMED": {"roce": 11.0, "pe": 40, "sector_pe": 25, "sales_ttm": 6.0, "fcf": 0.0, "fii_qoq_pp": -0.1, "pct_vs_200dma": -5.0},
            "WEAKSELL": {"roce": 3.0, "eps_negative": True, "sales_ttm": -8.0, "fcf": -50.0, "cfo_neg5": 3, "fii_qoq_pp": -0.8, "pct_from_52w_high": -45.0},
            "MICROHOLD": {"pe": 18, "sector_pe": 25, "fii_pct": 25, "dii_pct": 10, "pct_vs_200dma": 3.0},
            "MICROWK": {"eps_negative": True},
            "COREHOLD": {"pe": 22, "sector_pe": 25, "fii_pct": 30, "dii_pct": 15, "pct_vs_200dma": 4.0},
            "CORESELL": {"eps_negative": True, "pct_from_52w_high": -40.0},
        }
        verifs = {
            "WEAKSELL": {"answer": "- **Classification**: PERMANENT DETERIORATION.\n- **Final Decision**: EXECUTE SELL (negative EPS).", "as_of": "2026-12-16 10:00"},
            "TRIMMED": {"answer": "- **Classification**: TEMPORARY CYCLE.\n- **Final Decision**: HOLD & MONITOR (verify KPIs before selling).", "as_of": "2026-12-16 10:00"},
        }
        data = build_stocks_data(holdings, _sample_profile(), date(2026, 12, 16), fundamentals=fundamentals, verifications=verifs)
        self.assertEqual([r["symbol"] for r in data["loss_tails"]], ["WEAKSELL", "TRIMMED", "RISK_HOLD", "SAFEHOLD"])
        self.assertEqual([r["symbol"] for r in data["micro_gains"]], ["MICROWK", "MICROHOLD"])
        self.assertEqual([r["symbol"] for r in data["core_positions"]], ["CORESELL", "COREHOLD"])
        self.assertEqual(data["loss_tails"][0]["ai_verdict"]["call"], "SELL")
        self.assertEqual(data["loss_tails"][1]["ai_verdict"]["call"], "HOLD")

        md = build_stocks_report(holdings, _sample_profile(), date(2026, 12, 16), fundamentals=fundamentals, verifications=verifs)
        self.assertLess(md.index("## A. Tax-Loss Harvesting"), md.index("## B. Non-Loss Micro-Positions"))
        self.assertLess(md.index("## B. Non-Loss Micro-Positions"), md.index("## C. Core Stock & ETF Positions"))
        self.assertLess(md.index("## C. Core Stock & ETF Positions"), md.index("## D. Cross-Account Holdings"))
        self.assertIn("**AI: SELL**", md)
        self.assertIn("**Quant: TRIM 50% / VERIFY", md)
        self.assertIn("vs AI HOLD", md)

    def test_icici_summary_is_authoritative_and_regex_matches_cleanly(self):
        import json
        from src.ingest.loaders import INBOX_FILE_REGEXES, load_icici_equity

        self.assertIsNotNone(INBOX_FILE_REGEXES["icici_eqt_summary"].match("8500921200_PortFolioEqtSummary.csv"))
        self.assertIsNotNone(INBOX_FILE_REGEXES["icici_eqt_summary"].match("portfolio_eqt_summary_2026-12-18.csv"))
        self.assertIsNone(INBOX_FILE_REGEXES["icici_eqt_summary"].match("random_summary.csv"))

        with tempfile.TemporaryDirectory() as tmpdir:
            isin_cache = os.path.join(tmpdir, "isin_nse_map.json")
            with open(isin_cache, "w", encoding="utf-8") as f:
                json.dump({"INE731H01025": "ACE"}, f)

            # Older stale Eqportfolio has qty=48; newer PortFolioEqtSummary has qty=50
            with open(os.path.join(tmpdir, "1000000001_Eqportfolio.csv"), "w", encoding="utf-8") as f:
                f.write(
                    "Symbol,Qty,Avg.Price,LTP,Invested Value,Market Value,Unrealized Profit / Loss\n"
                    "ACE,48,1164.83,1328.50,55911.84,63768,7856.16\n"
                )
            with open(os.path.join(tmpdir, "1000000001_PortFolioEqtSummary.csv"), "w", encoding="utf-8") as f:
                f.write(
                    "Stock Symbol,Company Name,ISIN Code,Qty,Average Cost Price,Current Market Price,Value At Cost,Value At Market Price,Unrealized Profit/Loss\n"
                    "ACTCON,ACTION CONSTRUCTION EQUIPMENTS,INE731H01025,50,1171.50,1342.60,58575.00,67130.00,8555.00\n"
                )
            eq_df = load_icici_equity(tmpdir, isin_cache_path=isin_cache)
            self.assertEqual(len(eq_df), 1)
            row = eq_df.iloc[0]
            self.assertEqual(row["symbol"], "ACE")
            self.assertEqual(row["broker_symbol"], "ACTCON")
            self.assertEqual(row["name"], "ACTION CONSTRUCTION EQUIPMENTS")
            self.assertEqual(row["isin"], "INE731H01025")
            self.assertEqual(float(row["qty"]), 50.0)
            self.assertEqual(float(row["current_value"]), 67130.0)

            # Deleting legacy Eqportfolio leaves single-file PortFolioEqtSummary resolving via ISIN identically
            os.remove(os.path.join(tmpdir, "1000000001_Eqportfolio.csv"))
            eq_df_single = load_icici_equity(tmpdir, isin_cache_path=isin_cache)
            self.assertEqual(eq_df_single.iloc[0]["symbol"], "ACE")
            self.assertEqual(float(eq_df_single.iloc[0]["qty"]), 50.0)


if __name__ == "__main__":
    unittest.main()
