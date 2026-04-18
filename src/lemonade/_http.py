"""Shared HTTP session using tls-client with OkHttp4 Android TLS fingerprint."""
from __future__ import annotations

import re
from typing import Optional

import tls_client
from tls_client.response import Response

# Singleton session — reused across all requests so the underlying Go runtime
# is initialised once.  okhttp4_android_13 matches the TLS fingerprint of the
# OkHttp version bundled in the Lemonade APK.
_SESSION: Optional[tls_client.Session] = None


def session() -> tls_client.Session:
    global _SESSION
    if _SESSION is None:
        _SESSION = tls_client.Session(client_identifier="okhttp4_android_13")
    return _SESSION


def _redact(text: str) -> str:
    patterns = [
        (r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer <redacted>"),
        (r'("?(?:access[_-]?token|session[_-]?id|sessionId|authCode|secret[_-]?key|session[_-]?token)"?\s*[:=]\s*")([^"]+)',
         r"\1<redacted>"),
    ]
    for pattern, replacement in patterns:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def _short_body(text: str, limit: int = 600) -> str:
    text = _redact(text.replace("\n", "\\n"))
    if len(text) > limit:
        return text[:limit] + "... <truncated>"
    return text


def check(resp: Response, label: str) -> None:
    """Raise SystemExit with a clear message if the response is an HTTP error."""
    if (resp.status_code or 0) >= 400:
        raise SystemExit(f"{label} error {resp.status_code}: {_short_body(resp.text or '')}")
