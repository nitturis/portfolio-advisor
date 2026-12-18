from datetime import date
import os
import tempfile
import unittest

import pandas as pd

from src.analytics.engine import build_guidance_report
from src.ingest.fundamentals import (
    assess_stock_signal,
    fetch_symbol_fundamentals,
    parse_nse_quote_json,
    parse_nse_xbrl_shareholding,
    parse_screener_html,
    refresh_equity_fundamentals,
)


SAMPLE_QUOTE_WEAK = {
    "equityResponse": [
        {
            "metaData": {
                "closePrice": 263.1,
                "companyName": "Bajaj Electricals Limited",
                "isinCode": "INE193E01025",
            },
            "tradeInfo": {
                "lastPrice": 264.5,
                "deliveryToTradedQuantity": 47.3,
                "totalMarketCap": 30369645628.8,
            },
            "priceInfo": {"yearHigh": 490.0, "yearLow": 261.0},
            "secInfo": {
                "pdSymbolPe": "0",
                "pdSectorPe": "37.42",
                "basicIndustry": "Household Appliances",
            },
        }
    ]
}

SAMPLE_XBRL_CUR = """<?xml version="1.0" encoding="UTF-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance">
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="ShareholdingOfPromoterAndPromoterGroup_ContextI">0.6268</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="InstitutionsDomestic_ContextI">0.1597</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="InstitutionsForeign_ContextI">0.0536</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="NonInstitutions_ContextI">0.1599</ShareholdingAsAPercentageOfTotalNumberOfShares>
</xbrl>"""

SAMPLE_XBRL_PREV = """<?xml version="1.0" encoding="UTF-8"?>
<xbrl xmlns="http://www.xbrl.org/2003/instance">
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="ShareholdingOfPromoterAndPromoterGroup_ContextI">0.6269</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="InstitutionsDomestic_ContextI">0.1650</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="InstitutionsForeign_ContextI">0.0600</ShareholdingAsAPercentageOfTotalNumberOfShares>
  <ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="NonInstitutions_ContextI">0.1481</ShareholdingAsAPercentageOfTotalNumberOfShares>
</xbrl>"""


class FundamentalsTests(unittest.TestCase):
    def test_parse_nse_quote_json(self):
        parsed = parse_nse_quote_json(SAMPLE_QUOTE_WEAK)
        self.assertIsNone(parsed["pe"])
        self.assertTrue(parsed["eps_negative"])
        self.assertAlmostEqual(parsed["sector_pe"], 37.42)
        self.assertAlmostEqual(parsed["delivery_pct"], 47.3)
        self.assertAlmostEqual(parsed["mcap_cr"], 3037.0)
        self.assertLess(parsed["pct_from_52w_high"], -45.0)
        self.assertEqual(parsed["company_name"], "Bajaj Electricals Limited")
        self.assertEqual(parsed["isin"], "INE193E01025")

    def test_parse_nse_xbrl_shareholding(self):
        shp = parse_nse_xbrl_shareholding(SAMPLE_XBRL_CUR)
        self.assertAlmostEqual(shp["promoter_pct"], 62.68)
        self.assertAlmostEqual(shp["dii_pct"], 15.97)
        self.assertAlmostEqual(shp["fii_pct"], 5.36)
        self.assertAlmostEqual(shp["public_pct"], 15.99)

    def test_fetch_symbol_fundamentals_qoq_deltas(self):
        filings = [
            {"date": "30-SEP-2026", "xbrl": "https://xbrl/cur.xml"},
            {"date": "30-JUN-2026", "xbrl": "https://xbrl/prev.xml"},
        ]
        xbrl_map = {
            "https://xbrl/cur.xml": SAMPLE_XBRL_CUR,
            "https://xbrl/prev.xml": SAMPLE_XBRL_PREV,
        }
        data = fetch_symbol_fundamentals(
            "BAJAJELEC",
            quote_fetcher=lambda _s: SAMPLE_QUOTE_WEAK,
            shp_master_fetcher=lambda _s: filings,
            xbrl_fetcher=lambda url: xbrl_map[url],
        )
        self.assertAlmostEqual(data["fii_qoq_pp"], -0.64)
        self.assertAlmostEqual(data["dii_qoq_pp"], -0.53)
        self.assertEqual(data["shp_quarter"], "30-SEP-2026")

    def test_assess_stock_signal_distinguishes_weak_vs_quality_dip(self):
        weak_fund = {
            "eps_negative": True,
            "sector_pe": 37.4,
            "fii_pct": 5.36,
            "dii_pct": 15.97,
            "fii_qoq_pp": -0.64,
            "dii_qoq_pp": -0.53,
            "pct_from_52w_high": -46.0,
            "promoter_pct": 62.68,
            "delivery_pct": 47.3,
        }
        weak_sig = assess_stock_signal(weak_fund, is_loss=True, is_micro=True)
        self.assertIn("HARVEST / EXIT", weak_sig["verdict"])

        quality_fund = {
            "pe": 28.0,
            "sector_pe": 35.0,
            "eps_negative": False,
            "fii_pct": 18.0,
            "dii_pct": 14.0,
            "fii_qoq_pp": 0.45,
            "dii_qoq_pp": 0.25,
            "pct_from_52w_high": -12.0,
            "promoter_pct": 55.0,
            "delivery_pct": 52.0,
        }
        qual_sig = assess_stock_signal(quality_fund, is_loss=True, is_micro=True)
        self.assertIn("HOLD / CONSOLIDATE", qual_sig["verdict"])

        rich_pe_sig = assess_stock_signal(
            {"pe": 205.3, "sector_pe": 205.3, "eps_negative": False},
            is_loss=False,
            is_micro=False,
        )
        self.assertIn("Rich P/E 205.3", rich_pe_sig["summary"])

        above_dma_sig = assess_stock_signal(
            {**quality_fund, "pct_vs_200dma": 4.2},
            is_loss=True,
            is_micro=True,
        )
        self.assertIn(">200DMA", above_dma_sig["verdict"])

        below_dma_sig = assess_stock_signal(
            {**quality_fund, "pct_vs_200dma": -8.5},
            is_loss=True,
            is_micro=True,
        )
        self.assertIn("WAIT FOR 200DMA", below_dma_sig["verdict"])

    def test_parse_screener_html_and_bank_exemption(self):
        sample_html = """
        <h1>Infosys Ltd</h1>
        <ul>
          <li><span class="name">Current Price</span><span class="number">1,200</span></li>
          <li><span class="name">Book Value</span><span class="number">400</span></li>
          <li><span class="name">ROCE</span><span class="number">33.2</span></li>
          <li><span class="name">ROE</span><span class="number">23.6</span></li>
          <li><span class="name">Stock P/E</span><span class="number">35.4</span></li>
        </ul>
        <table class="ranges-table"><tr><th>Compounded Sales Growth</th></tr><tr><td>10 Years:</td><td>19%</td></tr><tr><td>5 Years:</td><td>27%</td></tr></table>
        <table class="ranges-table"><tr><th>Compounded Profit Growth</th></tr><tr><td>10 Years:</td><td>30%</td></tr><tr><td>5 Years:</td><td>24%</td></tr></table>
        <section id="balance-sheet"><table>
          <tr><td class="text">Equity Capital</td><td>151</td></tr>
          <tr><td class="text">Reserves</td><td>12,943</td></tr>
          <tr><td class="text">Borrowings</td><td>272</td></tr>
        </table></section>
        <section id="cash-flow"><table>
          <tr><td class="text">Cash from Operating Activity</td><td>1,200</td><td>1,800</td></tr>
          <tr><td class="text">Free Cash Flow</td><td>900</td><td>2,340</td></tr>
        </table></section>
        """
        scr = parse_screener_html(sample_html)
        self.assertEqual(scr["scr_company_name"], "Infosys Ltd")
        self.assertAlmostEqual(scr["roce"], 33.2)
        self.assertAlmostEqual(scr["book_value"], 400.0)
        self.assertAlmostEqual(scr["pb"], 3.0)
        self.assertAlmostEqual(scr["sales_5y"], 27.0)
        self.assertAlmostEqual(scr["profit_5y"], 24.0)
        self.assertAlmostEqual(scr["de"], 0.02)
        self.assertAlmostEqual(scr["fcf"], 2340.0)
        self.assertEqual(scr["cfo_neg5"], 0)

        # Banks exempt from ROCE < 15% penalty when ROE & Profit growth are healthy, and show P/B
        bank_sig = assess_stock_signal(
            {"pe": 16.9, "sector_pe": 16.6, "pb": 1.65, "roce": 7.0, "roe": 13.6, "profit_5y": 19.0, "industry": "Private Sector Bank"},
            is_loss=False,
            is_micro=False,
        )
        self.assertEqual(bank_sig["verdict"], "STRONG")
        self.assertIn("ROE 13.6%", bank_sig["summary"])
        self.assertIn("P/B 1.65x", bank_sig["summary"])

    def test_refresh_and_report_integration(self):
        holdings = pd.DataFrame([
            {
                "broker": "ICICI Direct",
                "symbol": "BAJAJELEC",
                "name": "BAJAJELEC",
                "isin": None,
                "asset_class": "Direct Equity",
                "plan_type": "N/A",
                "qty": 90.0,
                "avg_price": 550.0,
                "current_price": 265.0,
                "invested_value": 49500.0,
                "current_value": 23850.0,
                "unrealized_pnl": -25650.0,
            }
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = os.path.join(tmpdir, "fund.json")
            fund_map, stats = refresh_equity_fundamentals(
                holdings,
                cache_path=cache_path,
                fetcher=lambda sym, _c: {
                    "symbol": sym,
                    "eps_negative": True,
                    "sector_pe": 37.4,
                    "fii_pct": 5.36,
                    "dii_pct": 15.97,
                    "fii_qoq_pp": -0.64,
                    "dii_qoq_pp": -0.53,
                    "pct_from_52w_high": -46.0,
                },
            )
            self.assertEqual(stats["fetched"], 1)
            report = build_guidance_report(
                holdings,
                pd.DataFrame(),
                {"investor": {"dob": "1985-06-15"}, "goals": [], "liabilities": []},
                {},
                date(2026, 12, 15),
                cadence="weekly",
                fundamentals=fund_map,
            )
            self.assertIn("HARVEST / EXIT (Weak)", report)
            self.assertIn("FII+DII 21.3% (-1.17pp)", report)


if __name__ == "__main__":
    unittest.main()
