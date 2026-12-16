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


if __name__ == "__main__":
    unittest.main()
