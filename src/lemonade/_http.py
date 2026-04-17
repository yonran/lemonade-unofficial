"""Shared HTTP session using tls-client with OkHttp4 Android TLS fingerprint."""
from __future__ import annotations

import tls_client

# Singleton session — reused across all requests so the underlying Go runtime
# is initialised once.  okhttp4_android_13 matches the TLS fingerprint of the
# OkHttp version bundled in the Lemonade APK.
_SESSION: tls_client.Session | None = None


def session() -> tls_client.Session:
    global _SESSION
    if _SESSION is None:
        _SESSION = tls_client.Session(client_identifier="okhttp4_android_13")
    return _SESSION


def check(resp: tls_client.response.Response, label: str) -> None:
    """Raise SystemExit with a clear message if the response is an HTTP error."""
    if resp.status_code >= 400:
        raise SystemExit(f"{label} error {resp.status_code}: {resp.text}")
