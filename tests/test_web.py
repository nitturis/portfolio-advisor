import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from src.web.server import create_server, parse_multipart_files
from src.web.service import AdvisorConfig, save_inbox_upload


def _build_multipart_body(boundary: str, fields: list[tuple[str, str, bytes]]) -> tuple[str, bytes]:
    chunks: list[bytes] = []
    for field_name, filename, payload in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: text/csv\r\n\r\n".encode("ascii")
        )
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


class WebDashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["PORTFOLIO_WEB_QUIET"] = "1"
        self.tmp = tempfile.TemporaryDirectory()
        self.inbox = os.path.join(self.tmp.name, "inbox")
        os.makedirs(self.inbox, exist_ok=True)

        with open(os.path.join(self.inbox, "fixed_deposits.csv"), "w", encoding="utf-8") as f:
            f.write(
                "fd_id,bank,principal,interest_rate,maturity_date,auto_renew\n"
                "FD001,HDFC,1000000,7.1,2026-12-28,No\n"
            )
        with open(os.path.join(self.inbox, "1000000001_Eqportfolio.csv"), "w", encoding="utf-8") as f:
            f.write(
                "Symbol,Qty,Avg.Price,LTP,Invested Value,Market Value,Unrealized Profit / Loss\n"
                "BAJAJELEC,92,545.54,264.20,50190,24306,-25884\n"
                "INFY,20,1400.00,1800.00,28000,36000,8000\n"
            )
        with open(os.path.join(self.inbox, "1000000001_PortFolioEqtSummary.csv"), "w", encoding="utf-8") as f:
            f.write(
                "Stock Symbol,Company Name,ISIN Code,Qty,Average Cost Price,Current Market Price,Change %,Value At Cost,Value At Market Price,Realized Profit/Loss,Unrealized Profit/Loss,Unrealized Profit/Loss %,SLTP,Day Gain/Loss\n"
                "BAJELE,Bajaj Electricals Ltd,INE193E01025,92,545.54,264.20,0,50190,24306,0,-25884,-51.5,0,0\n"
                "INFTEC,Infosys Ltd,INE009A01021,20,1400.00,1800.00,0,28000,36000,0,8000,28.5,0,0\n"
            )

        self.profile_path = os.path.join(self.tmp.name, "profile.json")
        with open(self.profile_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "investor": {
                        "dob": "1985-06-15",
                        "retirement_age": 60,
                        "monthly_surplus": 100000,
                        "liquid_cash_and_savings": 500000,
                        "min_emergency_buffer": 1000000,
                        "annual_ltcg_exempt_limit": 125000,
                        "tax_slab_pct": 30,
                    },
                    "spouse": {"liquid_cash_and_savings": 0},
                    "goals": [
                        {
                            "label": "Child 1 Edu",
                            "target_year": 2031,
                            "target_amount_today": 1500000,
                            "inflation_pct": 8,
                            "priority": 1,
                            "preferred_fund": "DSP AGGRESSIVE HYBRID FUND - DIRECT PLAN",
                        }
                    ],
                    "liabilities": [],
                },
                f,
            )

        self.assets_path = os.path.join(self.tmp.name, "assets.json")
        with open(self.assets_path, "w", encoding="utf-8") as f:
            json.dump({"fixed_income_govt": {}, "real_estate_and_land": [], "planned_purchases": []}, f)

        self.sym_path = os.path.join(self.tmp.name, "symbol_map.json")
        with open(self.sym_path, "w", encoding="utf-8") as f:
            json.dump({}, f)

        self.fund_cache = os.path.join(self.tmp.name, "fund.json")
        with open(self.fund_cache, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "fetched_at": "2026-12-16",
                    "symbols": {
                        "BAJAJELEC": {
                            "symbol": "BAJAJELEC",
                            "industry": "Household Appliances",
                            "pe": -1,
                            "sector_pe": 35,
                            "roce": 2.9,
                            "sales_ttm": -5.0,
                            "fcf": 534.0,
                            "fii_qoq_pp": -0.9,
                            "fii_dii_total_pct": 21.3,
                            "fii_dii_qoq_pp": -0.9,
                            "pct_from_52w_high": -46.0,
                            "pct_vs_200dma": -20.2,
                            "eps_negative": True,
                        },
                        "INFY": {
                            "symbol": "INFY",
                            "industry": "Computers - Software",
                            "pe": 25.0,
                            "sector_pe": 28.0,
                            "fii_dii_total_pct": 52.0,
                            "pct_from_52w_high": -8.0,
                            "pct_vs_200dma": 5.0,
                            "roce": 38.0,
                            "sales_5y": 12.0,
                        },
                    },
                },
                f,
            )

        self.cfg = AdvisorConfig(
            inbox_dir=self.inbox,
            profile_path=self.profile_path,
            assets_path=self.assets_path,
            symbol_map_path=self.sym_path,
            price_cache_path=os.path.join(self.tmp.name, "prices.json"),
            fundamentals_cache_path=self.fund_cache,
            mf_analytics_cache_path=os.path.join(self.tmp.name, "mf.json"),
            verifications_cache_path=os.path.join(self.tmp.name, "verif.json"),
            decision_history_path=os.path.join(self.tmp.name, "decisions.json"),
            watchlist_path=os.path.join(self.tmp.name, "watchlist.json"),
            isin_cache_path=os.path.join(self.tmp.name, "isin_nse_map.json"),
            sector_kpis_cache_path=os.path.join(self.tmp.name, "sector_kpis.json"),
            history_db_path=os.path.join(self.tmp.name, "history.db"),
            llm_config_path=os.path.join(self.tmp.name, "llm_providers.json"),
            llm_secrets_dir=os.path.join(self.tmp.name, "llm_secrets"),
            auth_config_path=os.path.join(self.tmp.name, "web_auth.json"),
            reports_dir=os.path.join(self.tmp.name, "reports"),
        )
        with open(self.cfg.verifications_cache_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "BAJAJELEC": {
                        "ok": True,
                        "symbol": "BAJAJELEC",
                        "engine": "ollama:qwen3:latest",
                        "tools_used": ["get_screener_quarterly_results"],
                        "answer": "Classification: PERMANENT DETERIORATION.\nFinal Decision: EXECUTE SELL (negative EPS).",
                        "as_of": "2020-01-01 10:00",
                    }
                },
                f,
            )
        self.server = create_server(host="127.0.0.1", port=0, cfg=self.cfg)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _get(self, path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
            return resp.status, resp.read().decode("utf-8")

    def test_three_pages_and_broker_action_hooks_render(self) -> None:
        st1, page1 = self._get("/")
        self.assertEqual(st1, 200)
        self.assertIn("1. Portfolio Overview, Inbox &amp; Goal Plan", page1)
        self.assertIn("1000000001_Eqportfolio.csv", page1)
        self.assertIn("1000000001_PortFolioEqtSummary.csv", page1)
        self.assertIn("Bajaj Electricals Ltd", page1)
        self.assertIn("INE193E01025", page1)
        self.assertIn("65% Aggressive Hybrid + 35% Corporate Bond/Debt", page1)
        self.assertIn('id="alloc-pie-svg"', page1)
        self.assertIn('class="pie-slice"', page1)
        self.assertIn("focusPieSlice", page1)
        self.assertIn('id="seg-detail-tbody"', page1)
        self.assertIn("__SEG_DETAILS", page1)
        self.assertIn("hydrateMobileTables", page1)
        self.assertIn("table.mob-cards", page1)
        self.assertIn("kpi-tile-featured", page1)
        self.assertIn("window.location.href='/ai-audit'", page1)
        self.assertIn("/ai-audit?filter=SELL", page1)
        self.assertIn("/ai-audit?filter=TRIM", page1)
        self.assertIn("/stocks#cross-account", page1)
        self.assertIn("Mutual Funds Summary", page1)
        self.assertIn("/mutual-funds?action=BUY", page1)
        self.assertIn("/mutual-funds?action=SELL", page1)
        self.assertIn("/mutual-funds?action=TRIM", page1)

        st2, page2 = self._get("/stocks")
        self.assertEqual(st2, 200)
        self.assertIn("2. Stocks &amp; ETFs Action Workbench", page2)
        self.assertIn("https://kite.zerodha.com/connect/basket", page2)
        self.assertIn("https://secure.icicidirect.com", page2)
        self.assertIn("BAJAJELEC", page2)
        self.assertIn("Bajaj Electricals Ltd", page2)
        self.assertIn("ICICI: BAJELE", page2)
        self.assertIn('data-isin="INE193E01025"', page2)
        self.assertIn('title="ISIN: INE193E01025"', page2)
        self.assertIn("Infosys Ltd", page2)
        self.assertIn("ICICI: INFTEC", page2)
        self.assertIn('data-isin="INE009A01021"', page2)
        self.assertIn("executeIciciOrder('BAJAJELEC', 'SELL', 92", page2)
        self.assertIn("Buy Rs.", page2)
        self.assertIn("Inv:", page2)
        self.assertIn("/ai-audit?symbol=BAJAJELEC#ai-res-BAJAJELEC", page2)
        self.assertIn("Pre-Exit AI Verification Prompts", page2)
        self.assertIn("AI: SELL", page2)
        self.assertIn("/ai-audit#ai-res-BAJAJELEC", page2)
        _, page4 = self._get("/ai-audit")
        self.assertIn("Bajaj Electricals Ltd", page4)
        self.assertIn("ICICI: BAJELE", page4)
        self.assertIn('data-isin="INE193E01025"', page4)
        self.assertIn('title="ISIN: INE193E01025"', page4)
        self.assertLess(page2.index("A. Tax-Loss Harvesting"), page2.index("B. Non-Loss Micro-Positions"))
        self.assertLess(page2.index("B. Non-Loss Micro-Positions"), page2.index("C. Core Stock &amp; ETF Positions"))
        self.assertLess(page2.index("C. Core Stock &amp; ETF Positions"), page2.index("D. Cross-Account Holdings"))
        self.assertIn('id="sig-modal"', page2)
        self.assertIn('id="sector-concentration"', page2)
        self.assertIn("Household Appliances", page2)
        self.assertIn("Computers - Software", page2)
        self.assertIn('id="sector-filter"', page2)
        self.assertIn('id="sip-filter"', page2)
        self.assertIn("SIP: STOP", page2)
        self.assertIn("SIP: CONTINUE", page2)
        self.assertIn('class="sig-pill', page2)
        self.assertIn("explainSignal(", page2)

        st3, page3 = self._get("/mutual-funds")
        self.assertEqual(st3, 200)
        self.assertIn("3. Mutual Funds, Switches &amp; Tax Playbook", page3)
        self.assertIn("A. Consolidated Mutual Fund Recommendations (All Studies Reconciled)", page3)
        self.assertIn("Study 1: Tax / Switch", page3)
        self.assertIn("Study 2: Varsity Risk", page3)
        self.assertIn("Study 3: Passive / Fee", page3)
        self.assertIn("BUY / SIP Direct", page3)
        self.assertIn("SELL / Exit Regular", page3)
        self.assertIn("TRIM / Part-Switch", page3)
        self.assertIn("https://coin.zerodha.com/funds", page3)
        self.assertIn("executeCoinAction", page3)
        self.assertIn("data-mfbrk=", page3)
        self.assertIn("setMfBrokerFilter(", page3)
        self.assertIn("badge-broker-icici", page3)
        self.assertIn("badge-broker-zerodha", page3)
        self.assertIn("openMfStudyDetail(", page3)
        self.assertIn("id=\"mf-study-1\"", page3)
        self.assertIn("id=\"mf-study-2\"", page3)
        self.assertIn("id=\"mf-empty-row\"", page3)
        self.assertIn("resetMfFilters()", page3)
        self.assertIn('href="/sip-plan"', page3)
        self.assertLess(page3.index('id="mf-consolidated"'), page3.index('data-mfact="ALL"'))
        self.assertGreaterEqual(page3.count("Status &amp; Execute"), 5)
        self.assertLess(
            page3.index("A. Consolidated Mutual Fund Recommendations"),
            page3.index("B. Study Details Breakdown (Study 1: B.1–B.4 Tax/Switch"),
        )
        self.assertLess(
            page3.index("Study 2: B.5 Varsity Risk &amp; Quality Audit"),
            page3.index("C. Passive Core Step-by-Step Upgrade Plan"),
        )
        self.assertIn("C.2 Step-by-Step Regular MF → Direct Index / Gold ETF Execution Table", page3)
        self.assertLess(
            page3.index("C. Passive Core Step-by-Step Upgrade Plan"),
            page3.index("D. Fixed Deposit vs. Mutual Fund Execution &amp; Safeguard Plan"),
        )
        self.assertIn("D.2 Mandatory Capital Safeguards", page3)
        self.assertLess(
            page3.index("D. Fixed Deposit vs. Mutual Fund Execution &amp; Safeguard Plan"),
            page3.index("E. Tax-Saving Playbook"),
        )

        st7, page7 = self._get("/sip-plan")
        self.assertEqual(st7, 200)
        self.assertIn("7. SIP &amp; Kids Goal Plan", page7)
        self.assertIn("Budget Fit Check", page7)
        self.assertIn("A.1 Goal-by-Goal Monthly SIP Deployment", page7)
        self.assertIn("A.2 Consolidated Monthly Order Schedule", page7)
        self.assertIn("B.1 Kids Corpus Boost Summary", page7)
        self.assertIn("B.2 Exact Kids Horizon Buy Orders", page7)
        self.assertIn("B.3 Watchlist &amp; Market-Scan Satellite", page7)
        self.assertIn("setOneTimeSplit(", page7)
        self.assertIn("C. Existing Stock &amp; Mutual Fund SIP Audit", page7)
        self.assertIn('id="mf-existing-sips"', page7)
        self.assertIn("openC3SipFilter('STOP_PAUSE')", page7)
        self.assertIn("openC3SipFilter('STOP')", page7)
        self.assertIn("openC3SipFilter('PAUSE')", page7)
        self.assertIn("openC3SipFilter('STOCK_CONTINUE')", page7)
        self.assertIn("openC3SipFilter('MF_CONTINUE')", page7)
        self.assertIn("D. Demat ETF Execution Rules", page7)
        self.assertIn("<th>Broker / Account</th>", page7)
        self.assertIn("filterDematEtfs(", page7)
        self.assertLess(
            page7.index("A. Monthly SIP Deployment"),
            page7.index("B. One-Time Kids Target &amp; Watchlist Lumpsum Plan"),
        )
        self.assertLess(
            page7.index("B. One-Time Kids Target &amp; Watchlist Lumpsum Plan"),
            page7.index("C. Existing Stock &amp; Mutual Fund SIP Audit"),
        )
        self.assertLess(
            page7.index("C. Existing Stock &amp; Mutual Fund SIP Audit"),
            page7.index("D. Demat ETF Execution Rules"),
        )

        st4, page4 = self._get("/ai-audit")
        self.assertEqual(st4, 200)
        self.assertIn("4. Pre-Exit AI Verification Results (IPS [1.3.D])", page4)
        self.assertIn('id="ai-prompts-map"', page4)
        self.assertIn("copyAiPrompt(", page4)
        self.assertIn('<details class="ai-details">', page4)
        self.assertNotIn("<div>Is BAJAJELEC", page4)
        self.assertNotIn("before exiting.', 'Copied 1.3.D prompt", page4)
        self.assertIn("Given: <strong>2020-01-01 10:00</strong>", page4)
        self.assertIn("more than 1 week old", page4)
        self.assertIn("PERMANENT DETERIORATION", page4)
        self.assertIn("EXECUTE SELL (", page4)
        self.assertIn("ICICI SELL 92", page4)
        self.assertIn("AI &amp; Quant Aligned", page4)
        self.assertIn('data-fkey="SELL"', page4)
        self.assertIn('class="kpi-grid-ai"', page4)
        self.assertIn('kpi-search-tile', page4)
        self.assertNotIn('<div class="toolbar">', page4)
        self.assertIn("setAiFilterByKey", page4)
        self.assertIn("Quality:", page4)
        self.assertIn("Trajectory:", page4)
        self.assertIn("Valuation:", page4)
        self.assertIn("Coverage", page4)

        dec_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/decision",
            data=json.dumps({
                "symbol": "BAJAJELEC",
                "decision": "APPROVED",
                "call": "EXECUTE SELL",
                "score": 12,
                "coverage_pct": 92,
                "price": 264.2,
                "qty": 92,
                "tax_bucket": "Self (ICICI)",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(dec_req) as resp:
            self.assertEqual(resp.status, 200)
            dec_out = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(dec_out["ok"])
            self.assertEqual(dec_out["entry"]["decision"], "APPROVED")

        _, page4_after = self._get("/ai-audit")
        self.assertIn("Decision History &amp; Post-Call Outcome Tracker (1 logged", page4_after)
        self.assertIn("APPROVED", page4_after)

        st_api, api_body = self._get("/api/portfolio")
        self.assertEqual(st_api, 200)
        parsed = json.loads(api_body)
        self.assertEqual(len(parsed["inbox_files"]), 3)
        self.assertIn("ICICI Direct Equity Summary (Names & ISIN)", [f["kind"] for f in parsed["inbox_files"]])
        self.assertFalse(parsed["stocks"]["empty"])

    def test_multipart_inbox_upload_saves_valid_and_rejects_bad_ext(self) -> None:
        new_fd = b"fd_id,bank,principal,interest_rate,maturity_date,auto_renew\nFD002,SBI,500000,7.0,2027-06-01,No\n"
        ctype, body = _build_multipart_body(
            "----WebKitFormBoundaryTest123",
            [("files", "../../fixed_deposits.csv", new_fd)],
        )
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/upload",
            data=body,
            headers={"Content-Type": ctype},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["saved"], ["fixed_deposits.csv"])

        # Uploaded FD replaces old FD amount cleanly on reload
        _, page1 = self._get("/")
        self.assertIn("Rs. 1,000,000", page1)  # 500k FD + 500k liquid cash

        # Unsupported extension rejected with 400
        ctype_bad, body_bad = _build_multipart_body(
            "----WebKitFormBoundaryTestBad",
            [("files", "malware.exe", b"MZ")],
        )
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/upload",
            data=body_bad,
            headers={"Content-Type": ctype_bad},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req_bad)
        self.assertEqual(ctx.exception.code, 400)

    def test_parse_multipart_and_save_inbox_upload_guards(self) -> None:
        ctype, body = _build_multipart_body("bnd99", [("files", "test_Eqportfolio.csv", b"a,b\n1,2\n")])
        files = parse_multipart_files(ctype, body)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0][0], "test_Eqportfolio.csv")

        with self.assertRaises(ValueError):
            save_inbox_upload(self.inbox, "script.sh", b"echo hi")

    def test_csv_templates_and_other_investments_upload_ingestion(self) -> None:
        st_fd, fd_csv = self._get("/api/template/fixed_deposits.csv")
        self.assertEqual(st_fd, 200)
        self.assertIn("fd_id,holder,bank,principal,interest_rate", fd_csv)

        st_oi, oi_csv = self._get("/api/template/other_investments.csv")
        self.assertEqual(st_oi, 200)
        self.assertIn("investment_id,holder,category,name,invested_amount,current_value", oi_csv)

        # Upload other_investments.csv for Wife PPF + Daughter SSY + SGB
        uploaded_oi = (
            b"investment_id,holder,category,name,invested_amount,current_value,annual_contrib,monthly_contrib,interest_rate,maturity_date,notes\n"
            b"INV1,Spouse,PPF,HDFC PPF Wife,300000,350000,150000,0,7.10,2036-03-31,Wife PPF\n"
            b"INV2,Child_3,SSY,Sukanya SSY,100000,120000,50000,0,8.20,2041-03-31,Daughter SSY\n"
        )
        ctype, body = _build_multipart_body(
            "----BoundaryOI",
            [("files", "other_investments.csv", uploaded_oi)],
        )
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/upload",
            data=body,
            headers={"Content-Type": ctype},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)

        _, api_raw = self._get("/api/portfolio")
        api = json.loads(api_raw)
        self.assertAlmostEqual(api["summary"]["govt_total"], 470000.0, places=2)

        _, page1 = self._get("/")
        self.assertIn("HDFC PPF Wife", page1)
        self.assertIn("Sukanya SSY", page1)

    def test_settings_page_and_config_update(self):
        status, settings_html = self._get("/settings")
        self.assertEqual(status, 200)
        self.assertIn("Profile &amp; Goals Setup", settings_html)
        for token in (
            "goals-tbody",
            "liab-tbody",
            "bucket-tbody",
            "child-tbody",
            "plan-tbody",
            "re-tbody",
            "+ Add Goal",
            "+ Add Loan",
            "+ Add Broker Mapping",
            "+ Add Child",
            "+ Add Planned Purchase",
            "+ Add Property / Land",
            "Child 1 Edu",
        ):
            self.assertIn(token, settings_html)

        with open(self.profile_path, "r", encoding="utf-8") as f:
            prof = json.load(f)
        prof["investor"]["monthly_surplus"] = 175000

        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/config",
            data=json.dumps({"profile": prof}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])

        _, api_raw = self._get("/api/portfolio")
        api = json.loads(api_raw)
        self.assertEqual(api["config"]["profile"]["investor"]["monthly_surplus"], 175000)

        bad_prof = json.loads(json.dumps(prof))
        bad_prof["investor"]["dob"] = "invalid-date"
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/config",
            data=json.dumps({"profile": bad_prof}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req)
        self.assertEqual(ctx.exception.code, 400)

    def test_opportunities_and_watchlist_api(self) -> None:
        status, html = self._get("/opportunities")
        self.assertEqual(status, 200)
        self.assertIn("6. Opportunities", html)
        self.assertIn("6. Watchlist &amp; Investment Opportunities", html)
        self.assertIn('id="etf-redeploy"', html)
        self.assertIn("Step 1 → Step 2 One-Direction Execution Flow", html)
        self.assertIn('id="market-scan"', html)

        # Add a watchlist symbol via POST /api/watchlist
        add_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/watchlist",
            data=json.dumps({
                "action": "add",
                "symbol": "HDFCBANK",
                "sector": "Banking",
                "thesis": "Strong deposit franchise",
                "target_price": 1750,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(add_req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])

        status, html2 = self._get("/opportunities")
        self.assertEqual(status, 200)
        self.assertIn("HDFCBANK", html2)
        self.assertIn("Strong deposit franchise", html2)
        self.assertIn('id="opp-ips-map"', html2)
        self.assertIn("explainOppIps(&quot;HDFCBANK&quot;", html2)
        self.assertIn("What these scores mean", html2)
        self.assertIn("How 3-Axis IPS Scoring Works", html2)
        self.assertIn("hydrateColumnTooltips", html2)
        self.assertIn("explainColumnHelp", html2)
        self.assertIn("Step 1 → Step 2 One-Direction Execution Flow", html2)
        self.assertIn('id="market-scan"', html2)
        self.assertIn("Scan Market (ETFs + Nifty 50)", html2)

        # Verify POST /api/sip-split updates Tab 7 Watchlist Satellite allocation cleanly
        split_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/sip-split",
            data=json.dumps({"satellite_pct": 15}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(split_req) as resp:
            self.assertEqual(resp.status, 200)
            s_out = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(s_out["one_time_satellite_pct"], 15.0)

        st_sp, sp_html = self._get("/sip-plan")
        self.assertEqual(st_sp, 200)
        self.assertIn("Watchlist", sp_html)

        # Remove the symbol via POST /api/watchlist
        rm_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/watchlist",
            data=json.dumps({"action": "remove", "symbol": "HDFCBANK"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(rm_req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])

        status, html3 = self._get("/opportunities")
        self.assertEqual(status, 200)
        self.assertNotIn("Strong deposit franchise", html3)

        # Verify AI Audit page includes Decision Outcome Tracker & LLM Selector, and /api/llm-config works safely
        status_ai, ai_html = self._get("/ai-audit")
        self.assertEqual(status_ai, 200)
        self.assertIn("Decision History &amp; Post-Call Outcome Tracker", ai_html)
        self.assertIn('id="ai-llm-select"', ai_html)

        status_set, set_html = self._get("/settings")
        self.assertEqual(status_set, 200)
        self.assertIn('id="llm-tbody"', set_html)

        llm_save_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/llm-config",
            data=json.dumps({
                "default_provider": "gnani",
                "providers": [
                    {
                        "id": "gnani",
                        "label": "Gnani Vachana AI",
                        "kind": "openai_compat",
                        "endpoint": "https://api.vachana.ai/v1/chat/completions",
                        "model": "evon-v3.5",
                        "auth_header": "X-API-Key-ID",
                        "auth_prefix": "",
                        "extra_body": {"reasoning_effort": "none"},
                        "api_key": "fake_gnani_secret_for_web_test_999",
                        "enabled": True,
                    }
                ],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(llm_save_req) as resp:
            self.assertEqual(resp.status, 200)
            out_llm = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(out_llm["ok"])
            self.assertNotIn("fake_gnani_secret_for_web_test_999", json.dumps(out_llm))
            gnani_row = next(p for p in out_llm["providers"] if p["id"] == "gnani")
            self.assertTrue(gnani_row["ready"])
            self.assertTrue(gnani_row["has_key"])

        st_get_llm, raw_get_llm = self._get("/api/llm-config")
        self.assertEqual(st_get_llm, 200)
        self.assertNotIn("fake_gnani_secret_for_web_test_999", raw_get_llm)

    def test_login_session_protection_and_logout(self) -> None:
        import http.client

        # 1. Enable login via /api/auth/config (simulating Settings UI setup)
        setup_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/auth/config",
            data=json.dumps({"enabled": True, "username": "shiva", "new_password": "StrongPass!99"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(setup_req) as resp:
            self.assertEqual(resp.status, 200)
            out = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(out["enabled"])
            self.assertEqual(out["username"], "shiva")
            self.assertIn("pa_session=", resp.headers.get("Set-Cookie", ""))

        # 2. Unauthenticated browser request redirects 302 -> /login
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/stocks")
        r1 = conn.getresponse()
        r1.read()
        self.assertEqual(r1.status, 302)
        self.assertIn("/login?next=/stocks", r1.getheader("Location", ""))

        # 3. Unauthenticated API request returns 401
        conn.request("GET", "/api/portfolio")
        r_api = conn.getresponse()
        r_api.read()
        self.assertEqual(r_api.status, 401)

        # 4. /health and /login remain accessible
        conn.request("GET", "/health")
        r_h = conn.getresponse()
        r_h.read()
        self.assertEqual(r_h.status, 200)

        conn.request("GET", "/login")
        r_l = conn.getresponse()
        login_html = r_l.read().decode("utf-8")
        self.assertEqual(r_l.status, 200)
        self.assertIn("Sign In", login_html)

        # 5. Wrong password returns 401 and triggers 429 lockout after 5 failures
        for idx in range(6):
            conn.request(
                "POST",
                "/api/login",
                body=json.dumps({"username": "shiva", "password": "wrong"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            r_bad = conn.getresponse()
            r_bad.read()
            if idx < 5:
                self.assertEqual(r_bad.status, 401)
            else:
                self.assertEqual(r_bad.status, 429)

        # 6. Direct AuthManager session test + valid login after clearing limiter or fresh server
        from src.web.auth import AuthManager

        mgr = AuthManager(self.cfg.auth_config_path)
        self.assertTrue(mgr.is_enabled())
        self.assertTrue(mgr.verify_credentials("shiva", "StrongPass!99"))
        self.assertFalse(mgr.verify_credentials("shiva", "wrong"))
        tok = mgr.issue_session_token("shiva")
        conn.request("GET", "/stocks", headers={"Cookie": f"pa_session={tok}"})
        r_ok = conn.getresponse()
        stocks_html = r_ok.read().decode("utf-8")
        self.assertEqual(r_ok.status, 200)
        self.assertIn('href="/logout"', stocks_html)

        # 7. /logout clears cookie and redirects to /login
        conn.request("GET", "/logout", headers={"Cookie": f"pa_session={tok}"})
        r_out = conn.getresponse()
        r_out.read()
        self.assertEqual(r_out.status, 302)
        self.assertIn("Max-Age=0", r_out.getheader("Set-Cookie", ""))
        conn.close()


if __name__ == "__main__":
    unittest.main()
