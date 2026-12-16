from datetime import date
import os
import tempfile
import unittest

import pandas as pd

from src.analytics.reports import build_stocks_data, plan_mf_switches
from src.analytics.transactions import analyze_icici_equity_ledger
from src.ingest.loaders import load_icici_equity_transactions


class TransactionLedgerTests(unittest.TestCase):
    def test_load_and_fifo_tax_classification_and_fy_realized_gains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tx_dir = os.path.join(tmp, "transcations")
            os.makedirs(tx_dir, exist_ok=True)
            tsv_path = os.path.join(tx_dir, "1000000001_PortFolioEqtAll.xls")
            rows = [
                "Stock Symbol\tCompany Name\tISIN Code\tAction\tQuantity\tTransaction Price\tBrokerage\tTransaction Charges\tStampDuty\tSegment\tSTT Paid/Not Paid\tRemarks\tTransaction Date\tExchange",
                "ACTCON\tACTION CONSTRUCTION EQUIPMENTS\tINE731H01025\tBuy\t10\t800.00\t50.00\t1.00\t2.00\tTT\tSTT Paid\ticicidirect\t10-Jan-2025\tNSE",
                "ACTCON\tACTION CONSTRUCTION EQUIPMENTS\tINE731H01025\tBuy\t5\t900.00\t25.00\t0.50\t1.00\tTT\tSTT Paid\ticicidirect\t15-Jun-2026\tNSE",
                "ACTCON\tACTION CONSTRUCTION EQUIPMENTS\tINE731H01025\tBuy\t5\t950.00\t25.00\t0.50\t1.00\tTT\tSTT Paid\ticicidirect\t15-Aug-2026\tNSE",
                "ACTCON\tACTION CONSTRUCTION EQUIPMENTS\tINE731H01025\tBuy\t5\t960.00\t25.00\t0.50\t1.00\tTT\tSTT Paid\ticicidirect\t15-Oct-2026\tNSE",
                # Sell 4 shares on 2026-07-01 against the 2025-01-10 lot -> 4 * (1200 - 800) = +1600 LTCG in FY 2026-27
                "ACTCON\tACTION CONSTRUCTION EQUIPMENTS\tINE731H01025\tSell\t4\t1200.00\t20.00\t0.50\t0.00\tTT\tSTT Paid\ticicidirect\t01-Jul-2026\tNSE",
            ]
            with open(tsv_path, "w", encoding="utf-8") as f:
                f.write("\n".join(rows))

            tx_df = load_icici_equity_transactions(tmp)
            self.assertEqual(len(tx_df), 5)

            holdings = pd.DataFrame([
                {
                    "broker": "ICICI Direct",
                    "symbol": "ACE",
                    "name": "ACE",
                    "asset_class": "Direct Equity",
                    "plan_type": "N/A",
                    "qty": 21.0,
                    "avg_price": 890.0,
                    "current_price": 1300.0,
                    "invested_value": 18690.0,
                    "current_value": 27300.0,
                    "unrealized_pnl": 8610.0,
                },
                {
                    "broker": "ICICI Direct",
                    "symbol": "TESTMF",
                    "name": "Test Equity Regular Fund",
                    "asset_class": "Equity MF",
                    "plan_type": "Regular",
                    "qty": 100.0,
                    "avg_price": 100.0,
                    "current_price": 150.0,
                    "invested_value": 10000.0,
                    "current_value": 15000.0,
                    "unrealized_pnl": 5000.0,
                },
            ])

            stats = analyze_icici_equity_ledger(holdings, tx_df, date(2026, 12, 16))
            self.assertTrue(stats["available"])
            self.assertEqual(stats["fy_label"], "FY 2026-27")
            self.assertAlmostEqual(stats["summary"]["fy_realized_ltcg"], 1600.0, places=2)
            self.assertAlmostEqual(stats["summary"]["fy_realized_stcg"], 0.0, places=2)
            self.assertIn("ACE", stats["per_symbol"])
            ace_info = stats["per_symbol"]["ACE"]
            # Remaining: 6 shares from 2025-01-10 (LTCG) + 15 shares from 2026 (STCG)
            self.assertEqual(ace_info["ltcg_qty"], 6)
            self.assertEqual(ace_info["stcg_qty"], 15)
            self.assertTrue(ace_info["is_sip_active"])

            # Verify plan_mf_switches adjusts LTCG ceiling by realized equity LTCG
            profile = {"investor": {"annual_ltcg_exempt_limit": 125000, "realized_ltcg_fy": 0}}
            mf_plan = plan_mf_switches(holdings, profile, ledger_stats=stats)
            self.assertAlmostEqual(mf_plan["ltcg_limit"], 123400.0, places=2)

            # Verify build_stocks_data annotates ACE with LTCG/STCG & SIP
            stocks_data = build_stocks_data(holdings, profile, date(2026, 12, 16), ledger_stats=stats)
            self.assertEqual(len(stocks_data["core_positions"]), 1)
            self.assertIn("LTCG 6", stocks_data["core_positions"][0]["tax_lot_note"])
            self.assertIn("STCG 15", stocks_data["core_positions"][0]["tax_lot_note"])
            self.assertIn("ICICI SIP", stocks_data["core_positions"][0]["tax_lot_note"])


if __name__ == "__main__":
    unittest.main()
