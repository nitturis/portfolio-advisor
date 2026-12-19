"""Lightweight threaded HTTP server hosting the 3-page Portfolio Advisor web UI."""

import argparse
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
import traceback
from urllib.parse import parse_qs, quote, urlparse

from src.web.auth import SESSION_COOKIE_NAME, SESSION_TTL_SECONDS, AuthManager
from src.web.service import (
    CSV_TEMPLATES,
    AdvisorConfig,
    get_llm_settings,
    load_portfolio_dashboard,
    record_portfolio_decision,
    refresh_watchlist_metrics,
    save_inbox_upload,
    save_llm_settings,
    save_user_config,
    scan_market_opportunities,
    test_llm_settings,
    update_one_time_satellite_split,
    update_watchlist,
    verify_pre_exit_symbol,
)
from src.web.views import (
    render_ai_audit_page,
    render_login_page,
    render_mutual_funds_page,
    render_opportunities_page,
    render_overview_page,
    render_settings_page,
    render_sip_plan_page,
    render_stocks_page,
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def parse_multipart_files(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    """Parse uploaded files from a `multipart/form-data` request body without deprecated `cgi`."""
    if not content_type or "multipart/form-data" not in content_type.lower():
        raise ValueError("Expected multipart/form-data upload.")
    header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
    msg = BytesParser(policy=email_policy).parsebytes(header_block + body)
    if not msg.is_multipart():
        raise ValueError("Malformed multipart payload.")
    files: list[tuple[str, bytes]] = []
    for part in msg.iter_parts():
        filename = part.get_filename()
        if not filename:
            continue
        payload = part.get_payload(decode=True) or b""
        files.append((filename, payload))
    return files


def _safe_next_url(raw_next: str | None) -> str:
    val = str(raw_next or "/").strip()
    if not val.startswith("/") or val.startswith("//"):
        return "/"
    return val


def make_handler(cfg: AdvisorConfig):
    """Build a request handler class bound to `cfg`."""
    jobs_lock = threading.Lock()
    refresh_jobs: dict[str, dict] = {}
    auth_mgr = AuthManager(cfg.auth_config_path)

    def _start_bg_job(kind: str, fn) -> str:
        job_id = f"{kind}-{int(time.time() * 1000)}"
        with jobs_lock:
            refresh_jobs[job_id] = {"ok": True, "job_id": job_id, "status": "running", "kind": kind}

        def _worker() -> None:
            try:
                result = fn()
                with jobs_lock:
                    refresh_jobs[job_id] = {
                        "ok": True,
                        "job_id": job_id,
                        "status": "done",
                        "kind": kind,
                        "result": result,
                    }
            except Exception as exc:
                with jobs_lock:
                    refresh_jobs[job_id] = {
                        "ok": False,
                        "job_id": job_id,
                        "status": "error",
                        "kind": kind,
                        "error": str(exc),
                    }

        threading.Thread(target=_worker, daemon=True).start()
        return job_id

    class PortfolioHandler(BaseHTTPRequestHandler):
        server_version = "PortfolioAdvisorHTTP/1.0"

        def log_message(self, format: str, *args) -> None:
            # Keep server stdout concise; suppress noisy per-request noise when testing
            if os.environ.get("PORTFOLIO_WEB_QUIET") == "1":
                return
            super().log_message(format, *args)

        def _send_html(self, status: int, html_text: str, extra_headers: list[tuple[str, str]] | None = None) -> None:
            raw = html_text.encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                for hk, hv in (extra_headers or []):
                    self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _send_json(self, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None) -> None:
            raw = json.dumps(payload, default=str).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                for hk, hv in (extra_headers or []):
                    self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _send_redirect(self, location: str, extra_headers: list[tuple[str, str]] | None = None) -> None:
            try:
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                for hk, hv in (extra_headers or []):
                    self.send_header(hk, hv)
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                return

        def _session_cookie_header(self, token: str, max_age: int = SESSION_TTL_SECONDS) -> tuple[str, str]:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={int(max_age)}",
            )

        def _is_authenticated(self) -> bool:
            if not auth_mgr.is_enabled():
                return True
            return auth_mgr.extract_session_user(self.headers.get("Cookie")) is not None

        def _require_auth(self, is_api: bool = False) -> bool:
            if self._is_authenticated():
                return True
            if is_api:
                self._send_json(401, {"ok": False, "error": "Authentication required.", "login_url": "/login"})
            else:
                nxt = quote(self.path or "/", safe="/?=&")
                self._send_redirect(f"/login?next={nxt}")
            return False

        def do_GET(self) -> None:
            parsed_url = urlparse(self.path)
            path = parsed_url.path.rstrip("/") or "/"
            query = parse_qs(parsed_url.query)
            try:
                if path == "/health":
                    self._send_json(200, {"ok": True})
                    return

                if path == "/login":
                    next_url = _safe_next_url((query.get("next") or ["/"])[0])
                    if auth_mgr.is_enabled() and self._is_authenticated():
                        self._send_redirect(next_url)
                        return
                    self._send_html(200, render_login_page(next_url=next_url, auth_enabled=auth_mgr.is_enabled()))
                    return

                if path == "/logout":
                    clear_hdr = self._session_cookie_header("", max_age=0)
                    self._send_redirect("/login", extra_headers=[clear_hdr])
                    return

                if not self._require_auth(is_api=path.startswith("/api/")):
                    return

                if path == "/api/refresh-status":
                    job_id = str((query.get("id") or [""])[0]).strip()
                    with jobs_lock:
                        job = dict(refresh_jobs.get(job_id) or {})
                    if not job:
                        self._send_json(404, {"ok": False, "error": f"Unknown job id: {job_id}"})
                        return
                    self._send_json(200, job)
                    return

                if path.startswith("/api/template/"):
                    fname = path[len("/api/template/"):]
                    tpl = CSV_TEMPLATES.get(fname)
                    if tpl is None:
                        self._send_json(404, {"ok": False, "error": f"Unknown template: {fname}"})
                        return
                    raw = tpl.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if path == "/api/llm-config":
                    self._send_json(200, get_llm_settings(cfg, check_ollama=True))
                    return

                data = load_portfolio_dashboard(cfg, refresh_live=False, write_reports=False)
                data["auth"] = {"enabled": auth_mgr.is_enabled(), "username": auth_mgr.current_username()}
                if path == "/":
                    self._send_html(200, render_overview_page(data))
                elif path == "/stocks":
                    self._send_html(200, render_stocks_page(data))
                elif path == "/mutual-funds":
                    self._send_html(200, render_mutual_funds_page(data))
                elif path == "/sip-plan":
                    self._send_html(200, render_sip_plan_page(data))
                elif path == "/ai-audit":
                    self._send_html(200, render_ai_audit_page(data))
                elif path == "/opportunities":
                    self._send_html(200, render_opportunities_page(data))
                elif path == "/settings":
                    self._send_html(200, render_settings_page(data))
                elif path == "/api/portfolio":
                    self._send_json(200, data)
                else:
                    self._send_json(404, {"ok": False, "error": f"Unknown route: {path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc), "trace": traceback.format_exc()})

        def do_POST(self) -> None:
            parsed_url = urlparse(self.path)
            path = parsed_url.path.rstrip("/") or "/"
            query = parse_qs(parsed_url.query)
            is_async = str((query.get("async") or [""])[0]).strip() in ("1", "true", "yes")
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                return
            if length > MAX_UPLOAD_BYTES:
                self._send_json(413, {"ok": False, "error": "Payload exceeds 25 MB limit."})
                return

            body = self.rfile.read(length) if length > 0 else b""
            client_ip = (self.client_address[0] if self.client_address else "unknown")

            if path == "/api/login":
                try:
                    if auth_mgr.is_rate_limited(client_ip):
                        self._send_json(429, {"ok": False, "error": "Too many failed login attempts. Wait 60 seconds."})
                        return
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    user = str(req_json.get("username") or "").strip()
                    pw = str(req_json.get("password") or "")
                    next_url = _safe_next_url(req_json.get("next"))
                    if not auth_mgr.is_enabled():
                        self._send_json(400, {"ok": False, "error": "Web login is not enabled yet. Configure it in Settings."})
                        return
                    if not auth_mgr.verify_credentials(user, pw):
                        auth_mgr.record_failure(client_ip)
                        self._send_json(401, {"ok": False, "error": "Invalid username or password."})
                        return
                    auth_mgr.clear_failures(client_ip)
                    tok = auth_mgr.issue_session_token(auth_mgr.current_username())
                    self._send_json(
                        200,
                        {"ok": True, "username": auth_mgr.current_username(), "next": next_url},
                        extra_headers=[self._session_cookie_header(tok)],
                    )
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path == "/api/logout":
                self._send_json(200, {"ok": True}, extra_headers=[self._session_cookie_header("", max_age=0)])
                return

            if not self._require_auth(is_api=True):
                return

            if path == "/api/auth/config":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    enabled = bool(req_json.get("enabled", True))
                    username = str(req_json.get("username") or auth_mgr.current_username()).strip()
                    new_pw = str(req_json.get("new_password") or "")
                    cur_pw = str(req_json.get("current_password") or "")
                    if auth_mgr.is_enabled():
                        if not auth_mgr.verify_credentials(auth_mgr.current_username(), cur_pw):
                            self._send_json(401, {"ok": False, "error": "Current password is incorrect."})
                            return
                    res = auth_mgr.set_credentials(username, new_pw, enabled=enabled)
                    extra_hdrs = []
                    if res["enabled"]:
                        tok = auth_mgr.issue_session_token(res["username"])
                        extra_hdrs.append(self._session_cookie_header(tok))
                    else:
                        extra_hdrs.append(self._session_cookie_header("", max_age=0))
                    self._send_json(200, res, extra_headers=extra_hdrs)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/upload":
                try:
                    ctype = self.headers.get("Content-Type", "")
                    uploaded = parse_multipart_files(ctype, body)
                    if not uploaded:
                        self._send_json(400, {"ok": False, "error": "No files attached in upload."})
                        return
                    saved_names: list[str] = []
                    for fname, raw_bytes in uploaded:
                        saved_path = save_inbox_upload(cfg.inbox_dir, fname, raw_bytes)
                        saved_names.append(os.path.basename(saved_path))
                    self._send_json(200, {"ok": True, "saved": saved_names})
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/refresh":
                if is_async:
                    def _run_full() -> dict:
                        data = load_portfolio_dashboard(cfg, refresh_live=True, write_reports=True)
                        return {
                            "ok": True,
                            "ref_date": data["summary"]["ref_date"],
                            "refresh_stats": data["refresh_stats"],
                        }

                    job_id = _start_bg_job("full-refresh", _run_full)
                    self._send_json(202, {"ok": True, "status": "running", "job_id": job_id})
                    return
                try:
                    data = load_portfolio_dashboard(cfg, refresh_live=True, write_reports=True)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "ref_date": data["summary"]["ref_date"],
                            "refresh_stats": data["refresh_stats"],
                        },
                    )
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/verify-exit":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    sym = str(req_json.get("symbol") or "").strip().upper()
                    force = bool(req_json.get("force", False))
                    model = req_json.get("model")
                    provider = req_json.get("provider")
                    res = verify_pre_exit_symbol(cfg, sym, force=force, model=model, provider=provider)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/llm-config":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    act = str(req_json.get("action") or "save").strip().lower()
                    if act == "test":
                        res = test_llm_settings(
                            cfg,
                            provider=str(req_json.get("provider") or ""),
                            model=req_json.get("model"),
                        )
                    else:
                        res = save_llm_settings(cfg, req_json)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/config":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    res = save_user_config(
                        cfg,
                        profile=req_json.get("profile"),
                        other_assets=req_json.get("other_assets"),
                    )
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/decision":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    res = record_portfolio_decision(cfg, req_json)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/watchlist":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    res = update_watchlist(cfg, req_json)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/watchlist/refresh":
                if is_async:
                    job_id = _start_bg_job("watchlist-refresh", lambda: refresh_watchlist_metrics(cfg))
                    self._send_json(202, {"ok": True, "status": "running", "job_id": job_id})
                    return
                try:
                    res = refresh_watchlist_metrics(cfg)
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/watchlist/scan":
                if is_async:
                    job_id = _start_bg_job("watchlist-scan", lambda: scan_market_opportunities(cfg))
                    self._send_json(202, {"ok": True, "status": "running", "job_id": job_id})
                    return
                try:
                    res = scan_market_opportunities(cfg)
                    self._send_json(200, res)
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/sip-split":
                try:
                    req_json = json.loads(body.decode("utf-8") or "{}")
                    res = update_one_time_satellite_split(cfg, req_json.get("satellite_pct", 0.0))
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": f"Unknown POST route: {path}"})

    return PortfolioHandler


def create_server(host: str = "127.0.0.1", port: int = 8765, cfg: AdvisorConfig | None = None) -> ThreadingHTTPServer:
    config = cfg or AdvisorConfig()
    return ThreadingHTTPServer((host, port), make_handler(config))


def main() -> None:
    parser = argparse.ArgumentParser(description="Host the 3-page Portfolio Advisor web UI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--inbox", default="data/inbox", help="Inbox folder with CSV/XLS/XLSX files")
    parser.add_argument("--profile", default="config/user_profile.json", help="User profile JSON")
    parser.add_argument("--assets", default="config/other_assets.json", help="Other assets JSON")
    parser.add_argument("--symbol-map", default="config/symbol_map.json", help="Symbol override JSON")
    parser.add_argument(
        "--set-login",
        default="",
        help="Optional USERNAME:PASSWORD to initialize or rotate Web UI login credentials and exit",
    )
    args = parser.parse_args()

    cfg = AdvisorConfig(
        inbox_dir=args.inbox,
        profile_path=args.profile,
        assets_path=args.assets,
        symbol_map_path=args.symbol_map,
    )
    if args.set_login:
        if ":" not in args.set_login:
            raise SystemExit("Expected --set-login USERNAME:PASSWORD")
        u, p = args.set_login.split(":", 1)
        res = AuthManager(cfg.auth_config_path).set_credentials(u, p, enabled=True)
        print(f"Configured Web UI login for user '{res['username']}' in {cfg.auth_config_path}")
        return
    server = create_server(host=args.host, port=args.port, cfg=cfg)
    print(f"Portfolio Advisor Web UI running at http://{args.host}:{args.port}/")
    print("  Page 1 (Overview & Inbox) : /")
    print("  Page 2 (Stocks & Brokers) : /stocks")
    print("  Page 3 (MFs & Tax)        : /mutual-funds")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Portfolio Advisor Web UI.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
