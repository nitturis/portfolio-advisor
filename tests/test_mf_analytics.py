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


if __name__ == "__main__":
    unittest.main()
