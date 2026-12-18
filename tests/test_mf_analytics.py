from datetime import date, timedelta
import os
import tempfile
import unittest

import pandas as pd

from src.analytics.reports import build_mutual_funds_report
from src.ingest.mf_analytics import (
    BENCHMARK_NIFTY50_CODE,
    compute_mf_varsity_metrics,
    parse_mfapi_history,
    refresh_mf_analytics,
)


def _make_nav_series(years: float, monthly_returns: list[float], start_nav: float = 10.0) -> list[tuple[date, float]]:
    """Build daily-ish points across `years` cycling through `monthly_returns`."""
    start = date(2021, 1, 1)
    total_months = int(round(years * 12))
    points: list[tuple[date, float]] = [(start, start_nav)]
    nav = start_nav
    cur = start
    for m in range(total_months):
        ret = monthly_returns[m % len(monthly_returns)]
        # Add an intra-month point and month-end point
        mid = cur + timedelta(days=14)
        points.append((mid, round(nav * (1 + ret * 0.5), 4)))
        cur = cur + timedelta(days=30)
        nav = nav * (1 + ret)
        points.append((cur, round(nav, 4)))
    return points


def _to_mfapi_payload(points: list[tuple[date, float]]) -> dict:
    return {
        "status": "SUCCESS",
        "data": [
            {"date": dt.strftime("%d-%m-%Y"), "nav": f"{nav:.4f}"}
            for dt, nav in reversed(points)
        ],
    }


class MfAnalyticsTests(unittest.TestCase):
    def test_parse_mfapi_history_sorts_ascending(self):
        payload = {
            "data": [
                {"date": "15-12-2026", "nav": "120.5"},
                {"date": "01-01-2024", "nav": "100.0"},
            ]
        }
        pts = parse_mfapi_history(payload)
        self.assertEqual(pts[0], (date(2024, 1, 1), 100.0))
        self.assertEqual(pts[1], (date(2026, 12, 15), 120.5))

    def test_compute_mf_varsity_metrics_outperformer_vs_underperformer(self):
        bench_pts = _make_nav_series(5.5, [0.025, -0.02, 0.03, -0.015, 0.02, 0.015])
        strong_pts = _make_nav_series(5.5, [0.03, -0.008, 0.032, -0.005, 0.024, 0.018])
        weak_pts = _make_nav_series(5.5, [0.012, -0.028, 0.015, -0.022, 0.01, 0.006])

        strong_m = compute_mf_varsity_metrics(strong_pts, asset_class="Equity MF", bench_points=bench_pts)
        self.assertIsNotNone(strong_m["roll_3y_med"])
        self.assertIsNotNone(strong_m["roll_5y_med"])
        self.assertGreater(strong_m["sharpe"], 0.7)
        self.assertLess(strong_m["down_capture"], 95.0)
        self.assertEqual(strong_m["verdict"], "OUTPERFORMER / KEEP")

        weak_m = compute_mf_varsity_metrics(weak_pts, asset_class="Equity MF", bench_points=bench_pts)
        self.assertLess(weak_m["alpha_3y"], -2.0)
        self.assertEqual(weak_m["verdict"], "UNDERPERFORMER / REVIEW")

    def test_refresh_mf_analytics_and_report_rendering(self):
        bench_pts = _make_nav_series(4.5, [0.02, -0.015, 0.025, -0.01])
        fund_pts = _make_nav_series(4.5, [0.025, -0.005, 0.028, -0.004])
        payloads = {
            BENCHMARK_NIFTY50_CODE: _to_mfapi_payload(bench_pts),
            "120503": _to_mfapi_payload(fund_pts),
        }

        def fake_json(url: str):
            code = url.rstrip("/").split("/")[-1]
            return payloads[code]

        holdings = pd.DataFrame([
            {
                "broker": "Zerodha",
                "symbol": "PARAG PARIKH FLEXI CAP FUND - DIRECT PLAN",
                "name": "PARAG PARIKH FLEXI CAP FUND - DIRECT PLAN",
                "isin": "INF879O01027",
                "asset_class": "Equity MF",
                "plan_type": "Direct",
                "qty": 1000.0,
                "avg_price": 70.0,
                "current_price": 97.0,
                "invested_value": 70000.0,
                "current_value": 97000.0,
                "unrealized_pnl": 27000.0,
            }
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = os.path.join(tmpdir, "mf_analytics.json")
            analytics, stats = refresh_mf_analytics(
                holdings,
                isin_to_code={"INF879O01027": "120503"},
                cache_path=cache_file,
                json_fetcher=fake_json,
            )
            self.assertEqual(stats["fetched"], 1)
            self.assertTrue(os.path.exists(cache_file))

            report = build_mutual_funds_report(
                holdings,
                {"investor": {"monthly_surplus": 50000}, "goals": []},
                date(2026, 12, 16),
                mf_analytics=analytics,
            )
            self.assertIn("E. Varsity Fund Quality Audit", report)
            self.assertIn("OUTPERFORMER / KEEP", report)

    def test_passive_guide_classification_tracking_error_and_etf_liquidity(self) -> None:
        from src.ingest.mf_analytics import classify_mf_passive_profile, fetch_nse_etf_liquidity
        from src.analytics.reports import build_mutual_funds_data

        # 1. Classification & switch targets
        lc = classify_mf_passive_profile("SBI Large Cap Fund - Growth", plan_type="Regular", asset_class="Equity MF")
        self.assertIn("Nifty 50", lc["switch_target"])
        gold_fof = classify_mf_passive_profile("Kotak Gold Silver Passive FOF - Regular Plan", plan_type="Regular", asset_class="Gold & Silver")
        self.assertIn("GOLDBEES", gold_fof["switch_target"])
        them = classify_mf_passive_profile("Aditya Birla Sun Life PSU Equity Fund Regular", plan_type="Regular", asset_class="Equity MF")
        self.assertTrue(them["is_thematic"])
        self.assertIn("Nifty 500", them["switch_target"])

        # 2. Tracking difference & tracking error calculation
        pts = _make_nav_series(4.0, [0.008, 0.011, 0.007, 0.012])
        bench = _make_nav_series(4.0, [0.009, 0.012, 0.008, 0.013])
        res = compute_mf_varsity_metrics(pts, asset_class="Equity MF", bench_points=bench)
        self.assertIsNotNone(res["tracking_diff_pct"])
        self.assertIsNotNone(res["tracking_error_pct"])
        self.assertLess(res["tracking_diff_pct"], 0.0)

        # 3. ETF iNAV & bid-ask spread check
        liq = fetch_nse_etf_liquidity(
            "GOLDBEES",
            quote_fetcher=lambda s: {
                "quote": {"priceInfo": {"lastPrice": 62.50, "iNavValue": 62.40}},
                "trade": {"marketDeptOrderBook": {"bid": [{"price": 62.48}], "ask": [{"price": 62.52}]}},
            },
        )
        self.assertAlmostEqual(liq["inav"], 62.40, places=2)
        self.assertAlmostEqual(liq["premium_pct"], 0.16, places=2)
        self.assertLess(liq["spread_pct"], 0.15)
        self.assertIn("LIQUID / FAIR", liq["status"])

        # 4. Passive audit inside build_mutual_funds_data (splits same ETF held across ICICI & Zerodha)
        holdings = pd.DataFrame([
            {"broker": "ICICI Direct", "name": "SBI Large Cap Fund - Growth", "symbol": "SBILC", "isin": "", "asset_class": "Equity MF", "plan_type": "Regular", "qty": 100.0, "avg_price": 80.0, "current_price": 100.0, "invested_value": 8000.0, "current_value": 10000.0, "unrealized_pnl": 2000.0},
            {"broker": "ICICI Direct", "name": "NIPPON INDIA ETF GOLD BEES", "symbol": "GOLDBEES", "broker_symbol": "GOLDEX", "isin": "", "asset_class": "Gold & Silver", "plan_type": "N/A", "qty": 10.0, "avg_price": 90.0, "current_price": 100.0, "invested_value": 900.0, "current_value": 1000.0, "unrealized_pnl": 100.0},
            {"broker": "Zerodha", "name": "NEXT50IETF", "symbol": "NEXT50IETF", "broker_symbol": "NEXT50IETF", "isin": "", "asset_class": "Equity ETF / Index", "plan_type": "Equity", "qty": 50.0, "avg_price": 600.0, "current_price": 620.0, "invested_value": 30000.0, "current_value": 31000.0, "unrealized_pnl": 1000.0},
        ])
        mf_data = build_mutual_funds_data(
            holdings,
            {
                "investor": {"monthly_surplus": 50000},
                "goals": [
                    {"id": "k1", "label": "Child 1 Undergrad Education", "target_year": 2033, "target_amount_today": 2500000, "inflation_pct": 8, "priority": 1, "assigned_corpus": 100000, "preferred_fund": ""},
                    {"id": "g1", "label": "Retirement", "target_year": 2038, "target_amount_today": 10000000, "inflation_pct": 6, "priority": 2, "assigned_corpus": 0, "preferred_fund": ""},
                ],
                "broker_tax_buckets": {"ICICI Direct": "Self (Primary PAN)", "Zerodha": "Spouse (Wife PAN)"},
            },
            date(2026, 12, 17),
            etf_liquidity={"NEXT50IETF": liq},
            price_map={"NIFTYBEES": 294.4, "MID150BEES": 236.5, "JUNIORBEES": 720.0, "LIQUIDCASE": 110.5},
            sell_proceeds_est=250000.0,
        )
        self.assertTrue(mf_data["allocations"])
        self.assertTrue(mf_data["allocations"][0]["preferred_fund"])
        self.assertTrue(mf_data["allocations"][0]["sip_legs"])
        self.assertTrue(mf_data["sip_plan"]["new_sip_schedule"])
        self.assertLessEqual(mf_data["sip_plan"]["monthly_planned_rs"], mf_data["sip_plan"]["monthly_surplus"])
        ot = mf_data["sip_plan"]["one_time_plan"]
        self.assertEqual(ot["planning_budget"], 250000.0)
        self.assertFalse(ot["is_sample_budget"])
        self.assertGreater(ot["planned_rs"], 240000.0)
        self.assertLessEqual(ot["planned_rs"], ot["planning_budget"])
        self.assertTrue(ot["items"])
        self.assertEqual(ot["goal_summary"][0]["label"], "Child 1 Undergrad Education")

        # Verify Tab 6 -> Tab 7 ETF iNAV Gate + 15% Watchlist Satellite Sleeve
        gated_liq = {
            "NIFTYBEES": {"ltp": 294.4, "inav": 292.9, "premium_pct": 0.51, "turnover_cr": 150.0, "status": "LIQUID"},
            "MID150BEES": {"ltp": 250.0, "inav": 240.0, "premium_pct": 4.17, "turnover_cr": 8.0, "status": "RICH PREMIUM"},
            "JUNIORBEES": {"ltp": 720.0, "inav": 718.0, "premium_pct": 0.28, "turnover_cr": 40.0, "status": "LIQUID"},
            "LIQUIDCASE": {"ltp": 110.5, "inav": 110.4, "premium_pct": 0.09, "turnover_cr": 180.0, "status": "LIQUID"},
        }
        mf_gated = build_mutual_funds_data(
            holdings,
            {
                "investor": {"monthly_surplus": 50000, "one_time_satellite_pct": 15},
                "goals": [
                    {"id": "k1", "label": "Child 1 Undergrad Education", "target_year": 2038, "target_amount_today": 2500000, "inflation_pct": 8, "priority": 1, "assigned_corpus": 0, "preferred_fund": ""},
                ],
            },
            date(2026, 12, 17),
            etf_liquidity=gated_liq,
            price_map={"NIFTYBEES": 294.4, "MID150BEES": 250.0, "JUNIORBEES": 720.0, "LIQUIDCASE": 110.5},
            sell_proceeds_est=200000.0,
            opportunities={
                "qualified_buy_stocks": [
                    {
                        "symbol": "HDFCBANK",
                        "company_name": "HDFC Bank Ltd",
                        "source": "Watchlist",
                        "opp_kind": "BUY",
                        "opp_call": "BUY / ACCUMULATE",
                        "cmp": 1750.0,
                        "cap_room": 100000.0,
                        "quant_eval": {"score": 86},
                    }
                ]
            },
        )
        ot_g = mf_gated["sip_plan"]["one_time_plan"]
        self.assertEqual(ot_g["satellite_pct"], 15.0)
        self.assertEqual(ot_g["satellite_items"][0]["symbol"], "HDFCBANK")
        self.assertGreater(ot_g["satellite_planned_rs"], 25000.0)
        self.assertLessEqual(ot_g["planned_rs"], ot_g["planning_budget"])
        self.assertFalse(any(it["instrument"] == "MID150BEES" for it in ot_g["items"]))
        self.assertTrue(any("GATED" in str(it.get("gate_status") or "") for it in ot_g["items"]))
        self.assertEqual(mf_data["passive_audit"]["switch_to_index_count"], 1)
        self.assertGreater(mf_data["passive_audit"]["passive_core_pct"], 70.0)
        self.assertEqual(len(mf_data["passive_audit"]["etf_checks"]), 2)
        by_sym = {e["symbol"]: e for e in mf_data["passive_audit"]["etf_checks"]}
        self.assertEqual(by_sym["GOLDBEES"]["broker"], "ICICI Direct")
        self.assertEqual(by_sym["GOLDBEES"]["broker_symbol"], "GOLDEX")
        self.assertEqual(by_sym["GOLDBEES"]["b_short"], "Self (ICICI)")
        self.assertEqual(by_sym["NEXT50IETF"]["broker"], "Zerodha")
        self.assertEqual(by_sym["NEXT50IETF"]["b_short"], "Spouse (Zerodha)")


if __name__ == "__main__":
    unittest.main()
