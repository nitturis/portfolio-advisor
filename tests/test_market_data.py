import os
import tempfile
import unittest

import pandas as pd

from src.ingest.loaders import (
    load_icici_equity,
    load_icici_mf,
    load_json,
    load_zerodha_holdings,
)
from src.ingest.market_data import (
    is_mutual_fund_row,
    parse_amfi_nav_all,
    refresh_holdings_prices,
    resolve_yahoo_ticker,
)


SAMPLE_AMFI = """Open Ended Schemes(Debt Scheme - Money Market Fund)

Franklin Templeton Mutual Fund
101357;INF090I01619;-;Franklin India Money Market Fund - Regular Plan - Growth;55.5000;15-Dec-2026
153922;INF174KA1XX1;-;Kotak Gold Silver Passive FOF - Regular Plan - Growth;22.1250;15-Dec-2026
120503;INF740K01NZ1;-;DSP Aggressive Hybrid Fund - Direct Plan - Growth;75.0000;15-Dec-2026
"""


class MarketDataTests(unittest.TestCase):
    def test_parse_amfi_nav_all(self):
        by_isin, by_code, by_name = parse_amfi_nav_all(SAMPLE_AMFI)
        self.assertEqual(by_code["101357"], (55.5, "15-Dec-2026"))
        self.assertEqual(by_isin["INF740K01NZ1"], (75.0, "15-Dec-2026"))
        self.assertIn("DSP AGGRESSIVE HYBRID FUND DIRECT PLAN GROWTH", by_name)

        amfi_8col = (
            "Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date\n"
            "101357;INF090I01619;-;Franklin India Money Market Fund;Regular;Growth;56.1234;15-Dec-2026\n"
        )
        by_isin8, by_code8, _ = parse_amfi_nav_all(amfi_8col)
        self.assertEqual(by_code8["101357"], (56.1234, "15-Dec-2026"))
        self.assertEqual(by_isin8["INF090I01619"], (56.1234, "15-Dec-2026"))

    def test_resolve_yahoo_ticker(self):
        overrides = {"GOLDETF-E": "GOLDETF.NS", "HFIL-X": "526899.BO"}
        self.assertEqual(resolve_yahoo_ticker("BEL", overrides), "BEL.NS")
        self.assertEqual(resolve_yahoo_ticker("GOLDETF-E", overrides), "GOLDETF.NS")
        self.assertEqual(resolve_yahoo_ticker("SILVER-E", overrides), "SILVER.NS")
        self.assertEqual(resolve_yahoo_ticker("HFIL-X", overrides), "526899.BO")
        self.assertEqual(resolve_yahoo_ticker("SOMEBSE-X", {}), "SOMEBSE.BO")

    def test_is_mutual_fund_row_handles_gold_fof_vs_gold_etf(self):
        fof = pd.Series({"asset_class": "Gold & Silver", "plan_type": "Regular"})
        etf = pd.Series({"asset_class": "Gold & Silver", "plan_type": "N/A"})
        self.assertTrue(is_mutual_fund_row(fof))
        self.assertFalse(is_mutual_fund_row(etf))

    def test_refresh_holdings_prices_updates_and_caches(self):
        holdings = pd.DataFrame([
            {
                "broker": "ICICI Direct",
                "symbol": "FRANKLIN INDIA MONEY MARKET FUND-GROWTH",
                "name": "Franklin India Money Market Fund-Growth",
                "isin": None,
                "asset_class": "Debt MF",
                "plan_type": "Regular",
                "qty": 100.0,
                "avg_price": 40.0,
                "current_price": 50.0,
                "invested_value": 4000.0,
                "current_value": 5000.0,
                "unrealized_pnl": 1000.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "KOTAK GOLD SILVER PASSIVE FOF - REGULAR PLAN - GROWTH",
                "name": "Kotak Gold Silver Passive FOF - Regular Plan - Growth",
                "isin": None,
                "asset_class": "Gold & Silver",
                "plan_type": "Regular",
                "qty": 100.0,
                "avg_price": 20.0,
                "current_price": 19.0,
                "invested_value": 2000.0,
                "current_value": 1900.0,
                "unrealized_pnl": -100.0,
            },
            {
                "broker": "Zerodha",
                "symbol": "DSP AGGRESSIVE HYBRID FUND - DIRECT PLAN",
                "name": "DSP AGGRESSIVE HYBRID FUND - DIRECT PLAN",
                "isin": "INF740K01NZ1",
                "asset_class": "Hybrid MF",
                "plan_type": "Direct",
                "qty": 10.0,
                "avg_price": 60.0,
                "current_price": 70.0,
                "invested_value": 600.0,
                "current_value": 700.0,
                "unrealized_pnl": 100.0,
            },
            {
                "broker": "Zerodha",
                "symbol": "GOLDETF-E",
                "name": "GOLDETF-E",
                "isin": "INF769K01JP9",
                "asset_class": "Gold & Silver",
                "plan_type": "N/A",
                "qty": 50.0,
                "avg_price": 100.0,
                "current_price": 120.0,
                "invested_value": 5000.0,
                "current_value": 6000.0,
                "unrealized_pnl": 1000.0,
            },
            {
                "broker": "ICICI Direct",
                "symbol": "UNLISTEDTEST",
                "name": "UNLISTEDTEST",
                "isin": None,
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 10.0,
                "avg_price": 50.0,
                "current_price": 45.0,
                "invested_value": 500.0,
                "current_value": 450.0,
                "unrealized_pnl": -50.0,
            },
        ])
        smap = {
            "equity_overrides": {"GOLDETF-E": "GOLDETF.NS"},
            "mf_scheme_codes": {
                "FRANKLIN INDIA MONEY MARKET FUND-GROWTH": "101357",
                "KOTAK GOLD SILVER PASSIVE FOF - REGULAR PLAN - GROWTH": "153922",
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = os.path.join(tmpdir, "latest_prices.json")
            updated, stats = refresh_holdings_prices(
                holdings,
                symbol_map=smap,
                cache_path=cache_file,
                amfi_fetcher=lambda _url: SAMPLE_AMFI,
                yahoo_fetcher=lambda _tickers: {"GOLDETF.NS": (130.0, "2026-12-15")},
            )
            self.assertEqual(stats["updated_mf"], 3)
            self.assertEqual(stats["updated_eq"], 1)
            self.assertEqual(len(stats["unmatched"]), 1)
            self.assertAlmostEqual(updated.loc[0, "current_value"], 5550.0)
            self.assertAlmostEqual(updated.loc[1, "current_value"], 2212.5)
            self.assertAlmostEqual(updated.loc[2, "current_value"], 750.0)
            self.assertAlmostEqual(updated.loc[3, "current_value"], 6500.0)
            # Unmatched keeps export values
            self.assertAlmostEqual(updated.loc[4, "current_value"], 450.0)
            self.assertEqual(updated.loc[4, "price_source"], "export")

            # Offline fallback uses cache when network fails
            def fail_amfi(_url):
                raise RuntimeError("offline")

            def fail_yahoo(_tickers):
                raise RuntimeError("offline")

            cached_df, cached_stats = refresh_holdings_prices(
                holdings,
                symbol_map=smap,
                cache_path=cache_file,
                amfi_fetcher=fail_amfi,
                yahoo_fetcher=fail_yahoo,
            )
            self.assertTrue(cached_stats["used_cache"])
            self.assertEqual(cached_stats["updated_mf"], 3)
            self.assertEqual(cached_stats["updated_eq"], 1)
            self.assertAlmostEqual(cached_df.loc[3, "current_value"], 6500.0)

    def test_all_inbox_mf_schemes_have_isin_or_symbol_map_entry(self):
        smap = load_json("config/symbol_map.json")
        mf_codes = {k.upper(): v for k, v in smap.get("mf_scheme_codes", {}).items()}
        frames = [load_icici_equity("data/inbox"), load_icici_mf("data/inbox"), load_zerodha_holdings("data/inbox")]
        non_empty = [f for f in frames if not f.empty]
        if not non_empty:
            self.skipTest("No local inbox holdings present")
        holdings = pd.concat(non_empty, ignore_index=True)
        mf_rows = holdings[holdings.apply(is_mutual_fund_row, axis=1)]
        for _, row in mf_rows.iterrows():
            has_isin = bool(row["isin"]) and str(row["isin"]).upper() != "NONE"
            has_code = str(row["symbol"]).upper() in mf_codes
            self.assertTrue(has_isin or has_code, f"Unmapped MF scheme: {row['symbol']}")


if __name__ == "__main__":
    unittest.main()
