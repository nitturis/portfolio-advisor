from __future__ import annotations

from datetime import date
import os
import tempfile
import unittest

import pandas as pd

from src.analytics.ai_verifier import evaluate_pre_exit_quantitatively
from src.analytics.history_store import (
    evaluate_decision_outcomes,
    get_previous_score_deltas,
    record_score_snapshots,
)
from src.analytics.reports import build_opportunities_data
from src.ingest.sector_filings import (
    fetch_sector_kpis_for_symbol,
    parse_screener_bank_quarters,
    parse_sector_kpis_from_text,
)


class PathAExtensionsTests(unittest.TestCase):
    def test_sector_kpi_parsers_and_scorer_integration(self) -> None:
        bank_text = (
            "Q4FY26 Financial Results: Gross NPA stood at 1.32% and Net NPA at 0.38%. "
            "Net Interest Margin (NIM) was 3.45% while CASA ratio improved to 41.2%."
        )
        parsed_bank = parse_sector_kpis_from_text(bank_text, industry="Private Sector Bank")
        self.assertAlmostEqual(parsed_bank["gnpa_pct"], 1.32, places=2)
        self.assertAlmostEqual(parsed_bank["nnpa_pct"], 0.38, places=2)
        self.assertAlmostEqual(parsed_bank["nim_pct"], 3.45, places=2)
        self.assertAlmostEqual(parsed_bank["casa_pct"], 41.2, places=1)

        infra_text = "Strong execution with total unexecuted Order Book of Rs. 48,500 Cr as of Mar 2026."
        parsed_infra = parse_sector_kpis_from_text(infra_text, industry="Capital Goods")
        self.assertAlmostEqual(parsed_infra["order_book_cr"], 48500.0, places=1)

        screener_html = """
        <section id="quarters">
          <table>
            <tbody>
              <tr><td>Gross NPA %</td><td>1.80%</td><td>1.45%</td></tr>
              <tr><td>Net NPA %</td><td>0.45%</td><td>0.33%</td></tr>
            </tbody>
          </table>
        </section>
        """
        q_kpis = parse_screener_bank_quarters(screener_html)
        self.assertAlmostEqual(q_kpis["gnpa_pct"], 1.45, places=2)
        self.assertAlmostEqual(q_kpis["nnpa_pct"], 0.33, places=2)

        fetched = fetch_sector_kpis_for_symbol(
            "HDFCBANK",
            industry="Private Sector Bank",
            screener_html_fetcher=lambda url: screener_html,
            ann_fetcher=lambda sym: [
                {
                    "desc": "Outcome of Board Meeting Q4 Results",
                    "attchmntText": bank_text,
                    "attchmntFile": "https://example.com/res.pdf",
                    "an_dt": "2026-04-20",
                }
            ],
        )
        self.assertEqual(fetched["symbol"], "HDFCBANK")
        self.assertAlmostEqual(fetched["gnpa_pct"], 1.45, places=2)
        self.assertAlmostEqual(fetched["nnpa_pct"], 0.33, places=2)
        self.assertAlmostEqual(fetched["nim_pct"], 3.45, places=2)
        self.assertAlmostEqual(fetched["casa_pct"], 41.2, places=1)

        fund = {
            "industry": "Private Sector Bank",
            "roe": 16.5,
            "sales_5y": 14.0,
            "profit_5y": 15.0,
            "pe": 18.0,
            "sector_pe": 20.0,
            "fii_dii_total_pct": 55.0,
            "pct_from_52w_high": -8.0,
            "pct_vs_200dma": 2.0,
        }
        good_eval = evaluate_pre_exit_quantitatively(
            "HDFCBANK", fund, holding_ctx={"val": 50000, "pnl": 4000, "qty": 30}, sector_kpis={"gnpa_pct": 1.3, "nnpa_pct": 0.35, "nim_pct": 3.5}
        )
        weak_eval = evaluate_pre_exit_quantitatively(
            "WEAKBANK", fund, holding_ctx={"val": 50000, "pnl": 4000, "qty": 30}, sector_kpis={"gnpa_pct": 6.2}
        )
        self.assertGreater(good_eval["score"], weak_eval["score"])
        self.assertTrue(any("GNPA 1.3%" in b or "GNPA 1.30%" in b for b in good_eval["sector_kpi_badges"]))

    def test_sqlite_snapshots_deltas_and_decision_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "portfolio_history.db")
            prompts_day1 = [{
                "symbol": "INFY",
                "quant_eval": {"score": 72, "quality_score": 80, "coverage_pct": 85, "final_call": "HOLD"},
                "holding": {"ltp": 1800.0},
            }]
            prompts_day2 = [{
                "symbol": "INFY",
                "quant_eval": {"score": 78, "quality_score": 85, "coverage_pct": 90, "final_call": "HOLD"},
                "holding": {"ltp": 1890.0},
            }]

            self.assertEqual(record_score_snapshots(db_path, date(2026, 12, 10), prompts_day1, {"INFY": 1800.0}), 1)
            self.assertEqual(record_score_snapshots(db_path, date(2026, 12, 17), prompts_day2, {"INFY": 1890.0}), 1)

            deltas = get_previous_score_deltas(db_path, date(2026, 12, 17), {"INFY": 78})
            self.assertIn("INFY", deltas)
            self.assertEqual(deltas["INFY"]["prev_score"], 72)
            self.assertEqual(deltas["INFY"]["delta"], 6)
            self.assertEqual(deltas["INFY"]["prev_date"], "2026-12-10")

            decisions = [
                {"symbol": "SOLDCO", "decision": "EXECUTED", "call": "EXECUTE SELL", "price": 100.0, "qty": 10, "as_of": "2026-11-01 10:00"},
                {"symbol": "HELDCO", "decision": "APPROVED", "call": "HOLD", "price": 100.0, "qty": 10, "as_of": "2026-11-01 10:00"},
                {"symbol": "MISSEDCO", "decision": "APPROVED", "call": "EXECUTE SELL", "price": 100.0, "qty": 10, "as_of": "2026-11-01 10:00"},
            ]
            rows, summary = evaluate_decision_outcomes(
                decisions,
                {"SOLDCO": 80.0, "HELDCO": 115.0, "MISSEDCO": 120.0},
                ref_date=date(2026, 12, 17),
            )
            by_sym = {r["symbol"]: r for r in rows}
            self.assertIn("Avoided Loss", by_sym["SOLDCO"]["outcome_verdict"])
            self.assertAlmostEqual(by_sym["SOLDCO"]["return_pct"], -20.0, places=1)
            self.assertIn("Validated HOLD", by_sym["HELDCO"]["outcome_verdict"])
            self.assertAlmostEqual(by_sym["HELDCO"]["return_pct"], 15.0, places=1)
            self.assertIn("False SELL Risk", by_sym["MISSEDCO"]["outcome_verdict"])
            self.assertAlmostEqual(by_sym["MISSEDCO"]["return_pct"], 20.0, places=1)
            self.assertEqual(summary["total_decisions"], 3)
            self.assertEqual(summary["avoided_loss_count"], 1)
            self.assertEqual(summary["validated_hold_count"], 1)
            self.assertEqual(summary["false_sell_risk_count"], 1)

    def test_build_opportunities_data_guardrails(self) -> None:
        holdings = pd.DataFrame(
            [
                {"symbol": f"STK{i}", "scheme": f"STK{i}", "asset_class": "Direct Equity", "current_value": 10000.0, "invested": 9000.0, "pnl": 1000.0, "qty": 10}
                for i in range(18)
            ]
        )
        watchlist = {
            "items": [
                {"symbol": "STRONGNEW", "sector": "IT", "thesis": "High ROCE leader", "target_price": 2000.0},
                {"symbol": "CAPBREACH", "sector": "Banking", "thesis": "Healthy", "target_price": 1500.0},
            ]
        }
        # Put CAPBREACH at 90k out of 1,000,000 (9% > 8% cap) in holdings
        holdings_with_cap = pd.concat(
            [
                holdings,
                pd.DataFrame([{"symbol": "CAPBREACH", "scheme": "CAPBREACH", "asset_class": "Direct Equity", "current_value": 90000.0, "invested": 80000.0, "pnl": 10000.0, "qty": 50}]),
            ],
            ignore_index=True,
        )
        fundamentals = {
            "STRONGNEW": {
                "name": "Strong New Co",
                "industry": "IT",
                "roce": 35.0,
                "roe": 26.0,
                "sales_5y": 14.0,
                "profit_5y": 16.0,
                "pe": 22.0,
                "sector_pe": 28.0,
                "fii_dii_total_pct": 52.0,
                "pct_from_52w_high": -10.0,
                "pct_vs_200dma": -2.0,
            },
            "CAPBREACH": {
                "name": "Cap Breach Bank",
                "industry": "Private Sector Bank",
                "roe": 16.0,
                "sales_5y": 15.0,
                "profit_5y": 15.0,
                "pe": 16.0,
                "sector_pe": 19.0,
                "fii_dii_total_pct": 60.0,
                "pct_from_52w_high": -6.0,
                "pct_vs_200dma": 1.0,
            },
        }
        opp = build_opportunities_data(
            watchlist=watchlist,
            holdings=holdings_with_cap,
            investable_net_worth=1000000.0,
            ref_date=date(2026, 12, 17),
            fundamentals=fundamentals,
            price_map={"STRONGNEW": 1800.0, "CAPBREACH": 1400.0},
        )
        rows_by_sym = {r["symbol"]: r for r in opp["items"]}
        self.assertEqual(rows_by_sym["STRONGNEW"]["opp_call"], "BUY / ACCUMULATE")
        self.assertGreater(rows_by_sym["STRONGNEW"]["buy_qty"], 0)
        self.assertEqual(rows_by_sym["CAPBREACH"]["opp_call"], "AT 8% CAP LIMIT (HOLD)")
        self.assertEqual(rows_by_sym["CAPBREACH"]["buy_qty"], 0)

    def test_post_sell_etf_redeploy_plan_and_bulk_etf_parser(self) -> None:
        from src.analytics.reports import build_opportunities_data
        from src.ingest.mf_analytics import fetch_nse_etf_bulk_map

        raw_nse_etf = """{"data": [
            {"symbol": "NIFTYBEES", "ltP": "294.40", "nav": "292.86", "trdVal": 1607700000, "perChange30d": 1.04, "perChange365d": 0.31, "assets": "Nifty 50"},
            {"symbol": "MID150BEES", "ltP": "236.50", "nav": "235.45", "trdVal": 87700000, "perChange30d": 0.61, "perChange365d": 4.48, "assets": "Nifty Midcap 150"},
            {"symbol": "LIQUIDCASE", "ltP": "117.53", "nav": "117.47", "trdVal": 1984900000, "perChange30d": 0.45, "perChange365d": 5.01, "assets": "Liquid"},
            {"symbol": "MAFANG", "ltP": "241.46", "nav": "156.71", "trdVal": 89700000, "perChange30d": 3.31, "perChange365d": 41.93, "assets": "NYSE FANG+"}
        ]}"""
        etf_map = fetch_nse_etf_bulk_map(raw_json_text=raw_nse_etf)
        self.assertAlmostEqual(etf_map["MAFANG"]["premium_pct"], 54.08)
        self.assertGreater(etf_map["NIFTYBEES"]["turnover_cr"], 150.0)

        holdings = pd.DataFrame([
            {"broker": "Zerodha", "symbol": f"S{i}", "name": f"Stock {i}", "asset_class": "Direct Equity", "qty": 10, "current_value": 5000.0}
            for i in range(25)
        ])
        opp = build_opportunities_data(
            watchlist={"items": [{"symbol": "NIFTYBEES", "target_price": 0, "thesis": "Core"}, {"symbol": "MAFANG", "target_price": 0, "thesis": "US"}]},
            holdings=holdings,
            investable_net_worth=2000000.0,
            ref_date=date(2026, 12, 18),
            etf_liquidity=etf_map,
            sell_proceeds_est=100000.0,
            actual_eq_pct=57.1,
            target_eq_pct=53.0,
        )
        rows_by_sym = {r["symbol"]: r for r in opp["items"]}
        self.assertEqual(rows_by_sym["NIFTYBEES"]["opp_kind"], "BUY")
        self.assertEqual(rows_by_sym["MAFANG"]["opp_kind"], "AVOID")
        rp = opp["redeploy_plan"]
        self.assertTrue(rp["eq_overweight"])
        bmap = {b["symbol"]: b for b in rp["buckets"]}
        self.assertEqual(bmap["LIQUIDCASE"]["alloc_pct"], 35)
        self.assertEqual(bmap["NIFTYBEES"]["alloc_pct"], 35)
        self.assertGreater(bmap["NIFTYBEES"]["buy_qty"], 100)

    def test_market_scan_etf_and_nifty50_feed_opportunities(self) -> None:
        from src.analytics.reports import build_opportunities_data
        from src.ingest.fundamentals import fetch_nse_index_constituents, parse_nse_index_csv
        from src.ingest.mf_analytics import fetch_nse_etf_bulk_map

        csv_cands = parse_nse_index_csv("Company Name,Industry,Symbol,Series,ISIN Code\nDip Leader Ltd,IT,DIPSTOCK,EQ,INE001A01011\n")
        self.assertEqual(csv_cands[0]["symbol"], "DIPSTOCK")
        self.assertEqual(csv_cands[0]["isin"], "INE001A01011")

        raw_idx = """{"data": [
            {"symbol": "NIFTY 50", "lastPrice": 24500},
            {"symbol": "DIPSTOCK", "lastPrice": 1000, "yearHigh": 1250, "yearLow": 900, "perChange365d": -8.5, "meta": {"companyName": "Dip Leader Ltd", "industry": "IT"}},
            {"symbol": "NEARHIGH", "lastPrice": 990, "yearHigh": 1000, "yearLow": 800, "perChange365d": 12.0, "meta": {"companyName": "High Stock Ltd", "industry": "Banks"}}
        ]}"""
        cands = fetch_nse_index_constituents("NIFTY 50", raw_json_text=raw_idx)
        self.assertEqual([c["symbol"] for c in cands], ["DIPSTOCK", "NEARHIGH"])
        self.assertAlmostEqual(cands[0]["pct_from_52w_high"], -20.0)

        etf_map = fetch_nse_etf_bulk_map(raw_json_text="""{"data": [
            {"symbol": "NIFTYBEES", "ltP": "294.40", "nav": "292.86", "trdVal": 1600000000, "perChange365d": 1.2, "assets": "Nifty 50"},
            {"symbol": "MAFANG", "ltP": "240.00", "nav": "160.00", "trdVal": 80000000, "perChange365d": 35.0, "assets": "NYSE FANG+"}
        ]}""")
        holdings = pd.DataFrame([{"broker": "Zerodha", "symbol": "DIPSTOCK", "name": "Dip Leader Ltd", "asset_class": "Direct Equity", "qty": 10, "current_value": 10000.0}])
        fundamentals = {
            "DIPSTOCK": {
                "name": "Dip Leader Ltd",
                "industry": "IT",
                "last_price": 1000.0,
                "roce": 24.0,
                "roe": 22.0,
                "pe": 20.0,
                "sector_pe": 28.0,
                "pct_vs_200dma": -3.0,
                "pct_from_52w_high": -20.0,
                "fii_dii_total_pct": 52.0,
                "sales_5y": 16.0,
                "profit_5y": 18.0,
            }
        }
        opp = build_opportunities_data(
            watchlist={"items": []},
            holdings=holdings,
            investable_net_worth=1000000.0,
            ref_date=date(2026, 12, 18),
            fundamentals=fundamentals,
            etf_liquidity=etf_map,
            market_scan={"scanned_at": "2026-12-18 12:00", "candidates": cands},
        )
        self.assertTrue(opp["etf_market_scan"])
        self.assertTrue(opp["stock_market_scan"])
        by_etf = {e["symbol"]: e for e in opp["etf_market_scan"]}
        self.assertTrue(by_etf["NIFTYBEES"]["gate_ok"])
        self.assertFalse(by_etf["MAFANG"]["gate_ok"])
        self.assertEqual(opp["qualified_buy_stocks"][0]["symbol"], "DIPSTOCK")


if __name__ == "__main__":
    unittest.main()
