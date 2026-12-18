from datetime import datetime
import os
import tempfile
import unittest

from src.analytics.ai_verifier import (
    compute_verification_freshness,
    list_llm_providers,
    load_llm_config,
    parse_screener_quarters_html,
    resolve_llm_secret,
    run_ollama_pre_exit_verify,
    run_openai_compat_pre_exit_verify,
    save_llm_config,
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

    def test_openai_compat_gnani_tool_calling_and_secret_management(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secrets_dir = os.path.join(tmp, "llm_secrets")
            cfg_path = os.path.join(tmp, "llm_providers.json")
            os.makedirs(secrets_dir, exist_ok=True)
            with open(os.path.join(secrets_dir, "gnani"), "w", encoding="utf-8") as f:
                f.write("test_gnani_secret_value_987654321\n")

            listed = list_llm_providers(config_path=cfg_path, secrets_dir=secrets_dir, check_ollama=False)
            self.assertEqual(listed["default_provider"], "gnani")
            gnani = next(p for p in listed["providers"] if p["id"] == "gnani")
            self.assertTrue(gnani["ready"])
            self.assertTrue(gnani["has_key"])
            self.assertNotIn("test_gnani_secret_value_987654321", gnani["key_hint"])
            self.assertEqual(gnani["auth_header"], "X-API-Key-ID")
            self.assertEqual(gnani["extra_body"], {"reasoning_effort": "none"})
            self.assertEqual(resolve_llm_secret(gnani, secrets_dir=secrets_dir), "test_gnani_secret_value_987654321")

            # Save a second provider with a secret via save_llm_config and verify key never leaks in config JSON
            saved = save_llm_config(
                {
                    "default_provider": "openai",
                    "providers": [
                        gnani,
                        {
                            "id": "openai",
                            "label": "OpenAI",
                            "kind": "openai_compat",
                            "endpoint": "https://api.openai.com/v1/chat/completions",
                            "model": "gpt-4o-mini",
                            "auth_header": "Authorization",
                            "auth_prefix": "Bearer ",
                            "api_key": "sk-test-openai-1234567890",
                        },
                    ],
                },
                config_path=cfg_path,
                secrets_dir=secrets_dir,
            )
            self.assertEqual(saved["default_provider"], "openai")
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw_cfg_txt = f.read()
            self.assertNotIn("sk-test-openai-1234567890", raw_cfg_txt)
            self.assertTrue(os.path.isfile(os.path.join(secrets_dir, "openai")))

            # Verify OpenAI-compat tool-calling loop with custom X-API-Key-ID header and reasoning_effort
            turns = {"n": 0}
            seen_headers: dict = {}

            def fake_openai_post(_url: str, hdrs: dict, payload: dict) -> dict:
                turns["n"] += 1
                seen_headers.update(hdrs)
                self.assertEqual(payload.get("reasoning_effort"), "none")
                if turns["n"] == 1:
                    return {
                        "choices": [{
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [{
                                    "id": "tc_1",
                                    "type": "function",
                                    "function": {"name": "get_screener_quarterly_results", "arguments": '{"symbol": "INFY"}'},
                                }],
                            }
                        }]
                    }
                tool_msgs = [m for m in payload["messages"] if m.get("role") == "tool"]
                self.assertEqual(len(tool_msgs), 1)
                self.assertEqual(tool_msgs[0]["tool_call_id"], "tc_1")
                return {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "Classification: TEMPORARY CYCLE. Final Decision: HOLD & MONITOR.",
                        }
                    }]
                }

            res = run_openai_compat_pre_exit_verify(
                "INFY",
                "Check cycle vs structural deterioration",
                {"action_summary": "HOLD CORE"},
                endpoint="https://api.vachana.ai/v1/chat/completions",
                api_key=resolve_llm_secret(gnani, secrets_dir=secrets_dir),
                model="evon-v3.5",
                provider_id="gnani",
                auth_header="X-API-Key-ID",
                auth_prefix="",
                extra_body={"reasoning_effort": "none"},
                cache_path=os.path.join(tmp, "verif.json"),
                force=True,
                quarters_fetcher=lambda s: {"symbol": s, "quarters_by_period": [{"period": "Sep 2026", "Sales": "40000"}]},
                announcements_fetcher=lambda s: [{"date": "10-Dec-2026", "subject": "Press Release"}],
                chat_poster=fake_openai_post,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["engine"], "gnani:evon-v3.5")
            self.assertEqual(seen_headers.get("X-API-Key-ID"), "test_gnani_secret_value_987654321")
            self.assertEqual(res["tools_used"], ["get_screener_quarterly_results"])
            self.assertIn("HOLD & MONITOR", res["answer"])

            # Verify load_llm_config respects persisted default_provider
            reloaded = load_llm_config(config_path=cfg_path, secrets_dir=secrets_dir)
            self.assertEqual(reloaded["default_provider"], "openai")

    def test_prefetch_single_shot_and_429_retry_backoff(self) -> None:
        from unittest.mock import patch
        from src.analytics.ai_verifier import _post_json_with_rate_limit

        calls = {"n": 0}

        def single_shot_poster(_url: str, _hdrs: dict, payload: dict) -> dict:
            calls["n"] += 1
            self.assertNotIn("tools", payload)
            self.assertIn("Sep 2026", payload["messages"][1]["content"])
            return {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "Classification: TEMPORARY CYCLE. Final Decision: HOLD & MONITOR.",
                    }
                }]
            }

        with tempfile.TemporaryDirectory() as tmp:
            res = run_openai_compat_pre_exit_verify(
                "INFY",
                "Verify quarters",
                {"action_summary": "HOLD CORE"},
                endpoint="https://api.vachana.ai/v1/chat/completions",
                api_key="dummy_key",
                model="evon-v3.5",
                provider_id="gnani",
                cache_path=os.path.join(tmp, "verif.json"),
                force=True,
                quarters_fetcher=lambda s: {"symbol": s, "quarters_by_period": [{"period": "Sep 2026", "Sales": "40000"}]},
                announcements_fetcher=lambda s: [{"date": "10-Dec-2026", "subject": "Filing"}],
                chat_poster=single_shot_poster,
                prefetch_tools=True,
            )
            self.assertEqual(calls["n"], 1)
            self.assertEqual(
                res["tools_used"],
                ["get_stock_context", "get_screener_quarterly_results", "get_nse_corporate_announcements"],
            )

        # Test HTTP 429 automatic retry & backoff
        class _FakeResp:
            def __init__(self, code: int, data: dict, hdrs: dict | None = None) -> None:
                self.status_code = code
                self._data = data
                self.headers = hdrs or {}
                self.text = str(data)
                self.reason = "Too Many Requests" if code == 429 else "OK"

            def json(self) -> dict:
                return self._data

        seq = [
            _FakeResp(429, {"detail": "Request rate exceeded"}, {"Retry-After": "1"}),
            _FakeResp(200, {"choices": [{"message": {"content": "OK"}}]}),
        ]
        with patch("src.analytics.ai_verifier.requests.post", side_effect=seq), patch("src.analytics.ai_verifier.time.sleep") as mock_sleep:
            out = _post_json_with_rate_limit(
                "https://api.vachana.ai/v1/chat/completions",
                {},
                {"model": "evon-v3.5"},
                provider_id="gnani",
                min_interval_s=0.0,
            )
            self.assertEqual(out["choices"][0]["message"]["content"], "OK")
            mock_sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
