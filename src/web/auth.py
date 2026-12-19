"""Password hashing, HMAC session cookies, and brute-force protection for the Web UI."""

from __future__ import annotations

import hashlib
import hmac
from http.cookies import SimpleCookie
import json
import os
import secrets
import threading
import time

SESSION_COOKIE_NAME = "pa_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600
_PBKDF2_ITERATIONS = 200_000
_MAX_FAILS_WINDOW = 5
_LOCKOUT_SECONDS = 60


class AuthManager:
    """Thread-safe local credential store & stateless HMAC session verifier."""

    def __init__(self, auth_config_path: str = "llm_secrets/web_auth.json") -> None:
        self.auth_config_path = auth_config_path
        self._lock = threading.Lock()
        self._failed_by_ip: dict[str, list[float]] = {}

    def _read_file_cfg(self) -> dict:
        if not self.auth_config_path or not os.path.exists(self.auth_config_path):
            return {}
        try:
            with open(self.auth_config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_file_cfg(self, data: dict) -> None:
        parent = os.path.dirname(self.auth_config_path) or "."
        os.makedirs(parent, exist_ok=True)
        fd = os.open(self.auth_config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def _env_credentials(self) -> tuple[str, str] | None:
        env_pass = os.environ.get("PORTFOLIO_WEB_PASS", "")
        if not env_pass:
            return None
        env_user = os.environ.get("PORTFOLIO_WEB_USER", "admin").strip() or "admin"
        return env_user, env_pass

    def is_enabled(self) -> bool:
        if self._env_credentials() is not None:
            return True
        cfg = self._read_file_cfg()
        return bool(cfg.get("enabled") and cfg.get("username") and cfg.get("password_hash"))

    def current_username(self) -> str:
        env_creds = self._env_credentials()
        if env_creds is not None:
            return env_creds[0]
        cfg = self._read_file_cfg()
        return str(cfg.get("username") or "admin")

    def _session_secret(self) -> bytes:
        env_sec = os.environ.get("PORTFOLIO_WEB_SESSION_SECRET", "")
        if env_sec:
            return env_sec.encode("utf-8")
        cfg = self._read_file_cfg()
        sec_hex = str(cfg.get("session_secret") or "")
        if sec_hex:
            return bytes.fromhex(sec_hex)
        # Fallback ephemeral process key if env-only credentials are used without web_auth.json
        if not hasattr(self, "_ephemeral_secret"):
            self._ephemeral_secret = secrets.token_bytes(32)
        return self._ephemeral_secret

    @staticmethod
    def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
        return salt.hex(), dk.hex()

    def set_credentials(self, username: str, password: str, enabled: bool = True) -> dict:
        clean_user = str(username or "").strip()
        if not clean_user:
            raise ValueError("Username cannot be empty.")
        if enabled and len(password) < 6:
            raise ValueError("Password must be at least 6 characters.")
        with self._lock:
            existing = self._read_file_cfg()
            if password:
                salt_hex, hash_hex = self.hash_password(password)
            else:
                salt_hex = str(existing.get("salt") or "")
                hash_hex = str(existing.get("password_hash") or "")
                if enabled and (not salt_hex or not hash_hex):
                    raise ValueError("Password is required when enabling login.")
            # Rotate session secret on credential update so old cookies are invalidated
            new_secret = secrets.token_bytes(32).hex()
            doc = {
                "enabled": bool(enabled),
                "username": clean_user,
                "salt": salt_hex,
                "password_hash": hash_hex,
                "session_secret": new_secret,
                "updated_at": int(time.time()),
            }
            self._write_file_cfg(doc)
        return {"ok": True, "enabled": bool(enabled), "username": clean_user}

    def is_rate_limited(self, client_ip: str) -> bool:
        now = time.time()
        with self._lock:
            stamps = [t for t in self._failed_by_ip.get(client_ip, []) if now - t < _LOCKOUT_SECONDS]
            self._failed_by_ip[client_ip] = stamps
            return len(stamps) >= _MAX_FAILS_WINDOW

    def record_failure(self, client_ip: str) -> None:
        now = time.time()
        with self._lock:
            stamps = [t for t in self._failed_by_ip.get(client_ip, []) if now - t < _LOCKOUT_SECONDS]
            stamps.append(now)
            self._failed_by_ip[client_ip] = stamps

    def clear_failures(self, client_ip: str) -> None:
        with self._lock:
            self._failed_by_ip.pop(client_ip, None)

    def verify_credentials(self, username: str, password: str) -> bool:
        clean_user = str(username or "").strip()
        env_creds = self._env_credentials()
        if env_creds is not None:
            exp_user, exp_pass = env_creds
            return hmac.compare_digest(clean_user, exp_user) and hmac.compare_digest(password or "", exp_pass)
        cfg = self._read_file_cfg()
        if not cfg.get("enabled"):
            return False
        exp_user = str(cfg.get("username") or "")
        salt_hex = str(cfg.get("salt") or "")
        hash_hex = str(cfg.get("password_hash") or "")
        if not exp_user or not salt_hex or not hash_hex:
            return False
        if not hmac.compare_digest(clean_user, exp_user):
            return False
        _, cand_hex = self.hash_password(password or "", salt_hex=salt_hex)
        return hmac.compare_digest(cand_hex, hash_hex)

    def issue_session_token(self, username: str, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
        exp = int(time.time()) + int(ttl_seconds)
        nonce = secrets.token_urlsafe(12)
        payload = f"{username}|{exp}|{nonce}"
        sig = hmac.new(self._session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{exp}.{nonce}.{sig}"

    def verify_session_token(self, token: str) -> str | None:
        if not token or "." not in token:
            return None
        parts = token.split(".")
        if len(parts) != 3:
            return None
        exp_s, nonce, sig = parts
        try:
            exp = int(exp_s)
        except ValueError:
            return None
        if exp < int(time.time()):
            return None
        username = self.current_username()
        payload = f"{username}|{exp}|{nonce}"
        expected_sig = hmac.new(self._session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected_sig):
            return username
        return None

    def extract_session_user(self, cookie_header: str | None) -> str | None:
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        if morsel is None:
            return None
        return self.verify_session_token(morsel.value)
