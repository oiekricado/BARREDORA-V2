"""Autenticación sencilla con contraseña única y cookie firmada (HMAC-SHA256)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from typing import Any

from fastapi import Request, Response

COOKIE_NAME = "barredora_session"
SESSION_TTL_SECONDS = 14 * 24 * 3600


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class AuthManager:
    def __init__(self, password: str, session_secret: str = "") -> None:
        self.password = password or ""
        self.enabled = bool(self.password)
        secret = (session_secret or "").strip()
        if not secret:
            secret = hashlib.sha256(("barredora-os::" + self.password).encode("utf-8")).hexdigest()
        self._secret = secret.encode("utf-8")
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self.cookie_secure = os.environ.get("COOKIE_SECURE", "").strip().lower() in ("1", "true", "yes", "on")

    # ------------------------------------------------------------------ tokens
    def issue_token(self, now: float | None = None) -> str:
        now = time.time() if now is None else float(now)
        payload = {"exp": int(now + SESSION_TTL_SECONDS), "iat": int(now), "v": 1}
        body = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        signature = hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
        return f"{body}.{_b64encode(signature)}"

    def verify_token(self, token: str | None, now: float | None = None) -> bool:
        if not token or "." not in token:
            return False
        body, sig_text = token.rsplit(".", 1)
        try:
            expected = hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest()
            provided = _b64decode(sig_text)
            if not hmac.compare_digest(expected, provided):
                return False
            payload = json.loads(_b64decode(body).decode("utf-8"))
            exp = int(payload.get("exp", 0))
            current = time.time() if now is None else float(now)
            return exp > current
        except Exception:
            return False

    # ------------------------------------------------------------------ request
    def is_authenticated(self, request: Request) -> bool:
        if not self.enabled:
            return True
        return self.verify_token(request.cookies.get(COOKIE_NAME))

    def set_cookie(self, response: Response) -> None:
        response.set_cookie(
            key=COOKIE_NAME,
            value=self.issue_token(),
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=self.cookie_secure,
            path="/",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(key=COOKIE_NAME, path="/")

    # ------------------------------------------------------------- rate limit
    def _client_key(self, request: Request) -> str:
        client = request.client.host if request.client else "unknown"
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            client = forwarded.split(",")[0].strip() or client
        return client

    def login_blocked(self, request: Request) -> float:
        if not self.enabled:
            return 0.0
        key = self._client_key(request)
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if now - t < 300.0]
            self._failures[key] = recent
            if len(recent) >= 8:
                return max(1.0, 300.0 - (now - recent[0]))
        return 0.0

    def check_password(self, password: str) -> bool:
        if not self.enabled:
            return True
        return hmac.compare_digest((password or "").encode("utf-8"), self.password.encode("utf-8"))

    def record_failure(self, request: Request) -> None:
        if not self.enabled:
            return
        key = self._client_key(request)
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if now - t < 300.0]
            recent.append(now)
            self._failures[key] = recent[-20:]

    def record_success(self, request: Request) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._failures.pop(self._client_key(request), None)

    def status(self, request: Request) -> dict[str, Any]:
        return {"auth_required": self.enabled, "authenticated": self.is_authenticated(request)}
