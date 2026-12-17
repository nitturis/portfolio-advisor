from datetime import datetime
import os
import tempfile
import unittest

from src.analytics.ai_verifier import (
    compute_verification_freshness,
    parse_screener_quarters_html,
    run_ollama_pre_exit_verify,
)


class AiVerifierTests(unittest.TestCase):
    def test_parse_screener_quarters_html_period_aligned(self) -> None:
        html = """
        <section id="quarters">
          <table>
            <thead><tr><th></th><th>Jun 2026</th><th>Sep 2026</th></tr></thead>
            <tbody>
              <tr><td>Sales +</td><td>1,089</td><td>1,123</td></tr>
              <tr><td>YoY Sales growth</td><td>+2%</td><td>+1%</td></tr>
              <tr><td>OPM %</td><td>7%</td><td>6%</td></tr>
              <tr><td>Net Profit +</td><td>48</td><td>26</td></tr>
            </tbody>
          </table>
        </section>
        """
        parsed = parse_screener_quarters_html(html, last_n=6)
        self.assertEqual(parsed["periods"], ["Jun 2026", "Sep 2026"])
        qbp = parsed["quarters_by_period"]
        self.assertEqual(len(qbp), 2)
        self.assertEqual(qbp[1]["period"], "Sep 2026")
        self.assertEqual(qbp[1]["Sales"], "1,123")
        self.assertEqual(qbp[1]["OPM %"], "6%")

    def test_ollama_tool_calling_loop_and_cache(self) -> None:
        turns = {"n": 0}

        def fake_chat(_url: str, payload: dict) -> dict:
            turns["n"] += 1
            if turns["n"] == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"function": {"name": "get_stock_context", "arguments": {"symbol": "BAJAJELEC"}}},
                            {"function": {"name": "get_screener_quarterly_results", "arguments": {"symbol": "BAJAJELEC"}}},
                            {"function": {"name": "get_nse_corporate_announcements", "arguments": {"symbol": "BAJAJELEC"}}},
                        ],
                    }
                }
            # Verify tool responses were appended into messages
            tool_msgs = [m for m in payload["messages"] if m.get("role") == "tool"]
            self.assertEqual(len(tool_msgs), 3)
            return {
                "message": {
                    "role": "assistant",
                    "content": "Classification: PERMANENT DETERIORATION. Verify OPM% and YoY Sales growth. EXECUTE SELL.",
                }
            }

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = os.path.join(tmp, "verif.json")
            res = run_ollama_pre_exit_verify(
                "BAJAJELEC",
                "Verify cycle vs deterioration",
                {"action_summary": "HARVEST / EXIT"},
                model="qwen3:latest",
                cache_path=cache_file,
                quarters_fetcher=lambda s: {"symbol": s, "quarters_by_period": [{"period": "Sep 2026", "Sales": "1123"}]},
                announcements_fetcher=lambda s: [{"date": "15-Dec-2026", "subject": "Resignation"}],
                chat_poster=fake_chat,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["cached"])
            self.assertEqual(len(res["tools_used"]), 3)
            self.assertIn("PERMANENT DETERIORATION", res["answer"])

            # Second call reads from cache without calling fake_chat
            res2 = run_ollama_pre_exit_verify(
                "BAJAJELEC",
                "Verify cycle vs deterioration",
                {"action_summary": "HARVEST / EXIT"},
                model="qwen3:latest",
                cache_path=cache_file,
                chat_poster=fake_chat,
            )
            self.assertTrue(res2["cached"])
            self.assertEqual(turns["n"], 2)

    def test_freshness_flags_more_than_7_days_stale(self) -> None:
        now = datetime(2026, 12, 16, 23, 55)
        fresh = compute_verification_freshness("2026-12-16 20:00", ref_now=now)
        self.assertFalse(fresh["is_stale"])
        self.assertIn("h ago", fresh["age_label"])

        stale = compute_verification_freshness("2026-12-06 10:00", ref_now=now)
        self.assertTrue(stale["is_stale"])
        self.assertGreater(stale["age_days"], 7.0)
        self.assertEqual(stale["age_label"], "10d ago")

    def test_quantitative_evaluation_resolves_hedged_ai_and_strong_overrides(self) -> None:
        from src.analytics.ai_verifier import evaluate_pre_exit_quantitatively

        # Case 1: AI wrote PERMANENT DETERIORATION then hedged HOLD -> Quant confirms EXECUTE SELL
        hedged_res = evaluate_pre_exit_quantitatively(
            "WEAKCO",
            {
                "roce": 2.9,
                "eps_negative": True,
                "sales_ttm": -5.0,
                "fcf": -100.0,
                "cfo_neg5": 3,
                "fii_qoq_pp": -0.6,
                "dii_qoq_pp": -0.3,
                "pct_vs_200dma": -20.0,
            },
            {
                "answer": "- **Classification**: PERMANENT DETERIORATION\n- **Final Decision**: HOLD & MONITOR (verify KPIs before selling)",
            },
            {"qty": 100, "val": 15000, "pnl": -5000},
        )
        self.assertEqual(hedged_res["final_call"], "EXECUTE SELL")
        self.assertEqual(hedged_res["action_kind"], "SELL")
        self.assertEqual(hedged_res["rec_qty"], 100)
        self.assertEqual(hedged_res["consistency_kind"], "HEDGED_RESOLVED")
        self.assertLess(hedged_res["score"], 40)

        # Case 2: Strong quality stock where conservative AI mislabeled deterioration -> Quant HOLD
        strong_res = evaluate_pre_exit_quantitatively(
            "QUALITYCO",
            {
                "roce": 42.0,
                "roe": 34.0,
                "pe": 19.0,
                "sector_pe": 24.0,
                "sales_ttm": 16.0,
                "profit_ttm": 18.0,
                "fcf": 400.0,
                "fii_qoq_pp": 0.4,
                "dii_qoq_pp": 0.2,
                "pct_vs_200dma": 3.0,
            },
            {
                "answer": "- **Classification**: PERMANENT DETERIORATION\n- **Final Decision**: HOLD & MONITOR",
            },
            {"qty": 50, "val": 80000, "pnl": 10000},
        )
        self.assertEqual(strong_res["final_call"], "HOLD")
        self.assertEqual(strong_res["rec_qty"], 0)
        self.assertEqual(strong_res["consistency_kind"], "QUANT_OVERRIDE_HOLD")
        self.assertGreaterEqual(strong_res["score"], 70)

        # Case 3: Healthy compounder at extreme P/E peak -> PART-TRIM 25%
        trim_res = evaluate_pre_exit_quantitatively(
            "PEAKCO",
            {
                "roce": 16.0,
                "pe": 88.0,
                "sector_pe": 80.0,
                "pct_from_52w_high": -3.0,
                "sales_ttm": 25.0,
                "profit_ttm": 40.0,
                "fcf": 120.0,
                "pct_vs_200dma": 35.0,
            },
            {"answer": "- **Classification**: TEMPORARY CYCLE\n- **Final Decision**: HOLD & MONITOR"},
            {"qty": 66, "val": 350000, "pnl": 200000},
        )
        self.assertEqual(trim_res["final_call"], "PART-TRIM 25%")
        self.assertEqual(trim_res["rec_qty"], 17)

        # Case 4: Missing data (<55% coverage) NEVER emits EXECUTE SELL
        low_cov = evaluate_pre_exit_quantitatively(
            "NODATA",
            {"pct_from_52w_high": -30.0},
            {"answer": "- **Classification**: PERMANENT DETERIORATION\n- **Final Decision**: HOLD & MONITOR"},
            {"qty": 100, "val": 10000, "pnl": -1000},
        )
        self.assertEqual(low_cov["final_call"], "VERIFY / INSUFFICIENT DATA")
        self.assertEqual(low_cov["action_kind"], "VERIFY")
        self.assertLess(low_cov["coverage_pct"], 55)

        # Case 5: Core position (>=25k) where Quant weak vs AI Temporary Cycle -> REVIEW CONFLICT
        conflict = evaluate_pre_exit_quantitatively(
            "CYCLECORE",
            {
                "roce": 8.0,
                "profit_ttm": -10.0,
                "sales_ttm": 6.0,
                "fcf": -50.0,
                "cfo_neg5": 2,
                "pe": 85.0,
                "sector_pe": 40.0,
                "fii_qoq_pp": -0.6,
                "pct_vs_200dma": -12.0,
            },
            {"answer": "- **Classification**: TEMPORARY CYCLE\n- **Final Decision**: HOLD & MONITOR"},
            {"qty": 20, "val": 40000, "pnl": -2000},
        )
        self.assertEqual(conflict["final_call"], "REVIEW CONFLICT")
        self.assertEqual(conflict["consistency_kind"], "CORE_CONFLICT")

        # Case 6: Decision History persistence
        from src.analytics.ai_verifier import load_decision_history, record_decision_action
        with tempfile.TemporaryDirectory() as tmp:
            hist_path = os.path.join(tmp, "decision_history.json")
            entry = record_decision_action(
                hist_path, "WEAKCO", "APPROVED", call="EXECUTE SELL", score=12, coverage_pct=100, price=150.0, qty=100
            )
            self.assertEqual(entry["decision"], "APPROVED")
            loaded = load_decision_history(hist_path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["symbol"], "WEAKCO")


if __name__ == "__main__":
    unittest.main()
