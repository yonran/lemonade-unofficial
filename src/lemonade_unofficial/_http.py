"""Shared HTTP session using curl_cffi impersonation."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Optional, Protocol, cast

if TYPE_CHECKING:
    from curl_cffi.requests.session import HttpMethod

from curl_cffi import requests
from curl_cffi.requests.models import Response

# chrome_android passes Lemonade Cloudflare checks in live testing and preserves
# response.content as bytes. Plain urllib/requests are blocked by Error 1010;
# tls-client's Python wrapper corrupts binary bodies.
_IMPERSONATE = "chrome_android"


class HttpSession(Protocol):
    def get(self, url: str, **kwargs) -> Response:
        ...

    def post(self, url: str, **kwargs) -> Response:
        ...

    def execute_request(self, method: str, url: str, **kwargs) -> Response:
        ...


class CurlCffiSession:
    def __init__(self) -> None:
        self._session = requests.Session(impersonate=_IMPERSONATE)

    def get(self, url: str, **kwargs) -> Response:
        return self._session.get(url, **kwargs)

    def post(self, url: str, **kwargs) -> Response:
        return self._session.post(url, **kwargs)

    def execute_request(self, method: str, url: str, **kwargs) -> Response:
        return cast(Response, self._session.request(cast("HttpMethod", method), url, **kwargs))


_SESSION: Optional[CurlCffiSession] = None


def session() -> HttpSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = CurlCffiSession()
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
