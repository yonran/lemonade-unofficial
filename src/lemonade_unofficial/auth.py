"""Credential storage and OTP login flows for Lemonade and CMT."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import keyring
from keyring.errors import KeyringError
from platformdirs import user_config_dir

from lemonade_unofficial._http import session, check

SERVICE = "lemonade-insurance-cli"
ACCOUNT = "credentials"

# Non-secret preferences (email, device_id, account IDs, processing cursor).
# macOS: ~/Library/Application Support/lemonade-insurance-cli/config.json
# Linux: ~/.config/lemonade-insurance-cli/config.json
# Windows: %APPDATA%\lemonade-insurance-cli\config.json
CONFIG_DIR = Path(user_config_dir("lemonade-insurance-cli"))
CONFIG_FILE = CONFIG_DIR / "config.json"

# Only these keys are secrets — stored in the keychain.  Everything else goes
# to the plain config file.
_SECRET_KEYS = frozenset({"lemonade_access_token", "cmt_session_id"})
_TRIPS_KEYS = ("lemonade_access_token",)
_CMT_TRIPS_KEYS = ("cmt_device_id", "cmt_session_id")

LEMONADE_BASE = "https://api.lemonade.com/api/v1"
CMT_BASE = "https://lemonade-prod.cmtelematics.com"

APP_VERSION = "9.30.0"
APP_VERSION_CODE = "90300000"
SDK_VERSION = "cmt-sdk-v14.1.4-rc29174-a092c0e"

# Static CMT API key extracted from app data.
# Source: apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/AppConfiguration.smali
# reads AndroidManifest meta-data key "com.cmtelematics.api_key"; there is no
# runtime fallback (APIKEY_DEFAULT is empty). Extracted from
# base.apk versionName=9.7.0 versionCode=90070000 (pulled 2026-04-14),
# confirmed via cmt_sdk_persisted.xml key "api_key" on both that build and the
# live 9.30.0 app. In 9.30.0, AppConfiguration still reads the same manifest
# meta-data key.
CMT_API_KEY = "7d6f749deefe4247ae0b3925365684e6"


class CredentialStoreError(RuntimeError):
    """Raised when the local credential store cannot be read or written."""


def _credential_error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Config file helpers (non-secrets)
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """Return non-secret preferences from the config file, or {} if absent."""
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(config: dict) -> None:
    """Write non-secret preferences to the platform config file."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")


# ---------------------------------------------------------------------------
# Keychain helpers (secrets only)
# ---------------------------------------------------------------------------

def load_creds() -> Optional[dict]:
    """
    Return merged credentials (config file + keychain), or None if not logged in.

    Config file holds non-secrets (email, device_id, account IDs, processing
    cursor).  Keychain holds only lemonade_access_token and cmt_session_id.
    Secrets win on key collision so they are never shadowed by stale config.
    """
    try:
        raw = keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError as exc:
        raise CredentialStoreError(f"Cannot read credentials from keychain: {exc}") from exc
    if not raw:
        return None
    return {**load_config(), **json.loads(raw)}


def save_creds(creds: dict) -> None:
    """Split creds: non-secrets → config file, secrets → keychain.

    Merge with existing values so callers that update only CMT state do not
    drop the Lemonade access token, and vice versa.
    """
    existing_config = load_config()
    try:
        existing_raw = keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError as exc:
        raise CredentialStoreError(f"Cannot read credentials from keychain: {exc}") from exc
    existing_secrets = json.loads(existing_raw) if existing_raw else {}

    save_config({
        **existing_config,
        **{k: v for k, v in creds.items() if k not in _SECRET_KEYS},
    })
    try:
        keyring.set_password(
            SERVICE, ACCOUNT,
            json.dumps({
                **existing_secrets,
                **{k: v for k, v in creds.items() if k in _SECRET_KEYS},
            }),
        )
    except KeyringError as exc:
        raise CredentialStoreError(f"Cannot write credentials to keychain: {exc}") from exc


def require_creds() -> dict:
    try:
        creds = load_creds()
    except CredentialStoreError as exc:
        raise SystemExit(str(exc)) from exc
    if creds is None:
        raise SystemExit("No credentials found. Run `lemonade login` first.")
    return creds


def inspect_credential_status() -> dict:
    """
    Inspect local credential storage without exposing secret values.

    Returns key names and readiness booleans so `lemonade auth-status` can debug
    config-file edits, Keychain access failures, and incomplete login state.
    """
    config: dict = {}
    config_error = None
    if CONFIG_FILE.exists():
        try:
            config = json.loads(CONFIG_FILE.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            config_error = _credential_error(exc)

    keyring_backend = type(keyring.get_keyring()).__name__
    secrets: dict = {}
    keyring_error = None
    keyring_raw_present = False
    try:
        raw = keyring.get_password(SERVICE, ACCOUNT)
        keyring_raw_present = raw is not None
        if raw:
            try:
                secrets = json.loads(raw)
            except json.JSONDecodeError as exc:
                keyring_error = f"Stored keychain payload is not JSON: {_credential_error(exc)}"
    except KeyringError as exc:
        keyring_error = _credential_error(exc)

    merged = {**config, **secrets}
    missing_trips = [key for key in _TRIPS_KEYS if not merged.get(key)]
    missing_cmt = [key for key in _CMT_TRIPS_KEYS if not merged.get(key)]

    return {
        "service": SERVICE,
        "account": ACCOUNT,
        "config_file": str(CONFIG_FILE),
        "config_exists": CONFIG_FILE.exists(),
        "config_error": config_error,
        "config_keys": sorted(config.keys()),
        "keyring_backend": keyring_backend,
        "keyring_raw_present": keyring_raw_present,
        "keyring_error": keyring_error,
        "secret_keys": sorted(secrets.keys()),
        "ready_for_trips": not missing_trips and not config_error and not keyring_error,
        "ready_for_cmt_trips": not missing_cmt and not config_error and not keyring_error,
        "missing_trips_keys": missing_trips,
        "missing_cmt_trips_keys": missing_cmt,
    }


# ---------------------------------------------------------------------------
# Lemonade OTP login
# ---------------------------------------------------------------------------

def _lemonade_post(path: str, body: dict, access_token: Optional[str] = None) -> dict:
    """POST to the Lemonade monolith API and return parsed JSON."""
    from lemonade_unofficial.api import _lemonade_headers  # avoid circular import at module level
    url = f"{LEMONADE_BASE}/{path}"
    resp = session().post(url, json=body, headers=_lemonade_headers(access_token))
    check(resp, f"Lemonade {path}")
    return resp.json()


def lemonade_presign(email: str, channel: str = "email") -> str:
    """
    POST /api/v1/users/presign — initiate Lemonade OTP.

    Source: apktool-9.30.0/smali_classes5/com/lemoandeinc/model/request/auth/PresignOtpRequest.smali.
    Fields: email → "email", channel → "preferred_channel"
    (OtpChannel enum: EMAIL→"email", SMS→"sms").

    Returns the session_id from the response.
    """
    resp = _lemonade_post("users/presign", {"email": email, "preferred_channel": channel})
    session_id = resp.get("session_id")
    if not session_id:
        raise SystemExit(f"Unexpected presign response: {resp}")
    return session_id


def lemonade_sign_in_otp(session_id: str, email: str, otp_code: str) -> str:
    """
    POST /api/v1/users/sign_in_otp — complete Lemonade OTP login.

    Source: apktool-9.30.0/smali_classes5/com/lemoandeinc/model/request/auth/SignInOtpRequest.smali.
    Fields: sessionId→"session_id", email→"email", otpCode→"otp_code", params→"context".
    Response model: com.lemoandeinc.model.user.UserModel; field access_token saved as
    lemonade_access_token.

    Returns access_token.
    """
    resp = _lemonade_post(
        "users/sign_in_otp",
        {
            "session_id": session_id,
            "email": email,
            "otp_code": otp_code,
            "context": {},
        },
    )
    token = resp.get("access_token")
    if not token:
        raise SystemExit(f"Unexpected sign_in_otp response: {resp}")
    return token


# ---------------------------------------------------------------------------
# CMT OTP login
# ---------------------------------------------------------------------------

def _cmt_headers_no_session(cmt_device_id: str) -> dict:
    """CMT headers for pre-session requests (no X-Cmt-Session-id).

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/PassThruRequester$CmtRequestBuilder.smali.
    """
    return {
        "X-Cmt-Api-Key": CMT_API_KEY,
        "X-Cmt-Deviceid": cmt_device_id,
        "X-Cmt-Version": f"{APP_VERSION}/android/{SDK_VERSION}",
        "X-Cmt-Locale": "en_US",
    }


def _cmt_post_no_session(path: str, body: dict, cmt_device_id: str) -> dict:
    url = f"{CMT_BASE}{path}"
    headers = _cmt_headers_no_session(cmt_device_id)
    resp = session().post(url, json=body, headers=headers)
    check(resp, f"CMT {path}")
    return resp.json()


def cmt_login_step1(email: str, cmt_device_id: str) -> None:
    """
    POST /mobile/v3/login_step1 — initiate CMT OTP.

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/mobilesdk/core/internal/auth/service/model/LoginStep1Request.smali.
    Fields: email?, accountId?, mobile? (all nullable).
    Email alone is sufficient. No structured response data — just status.
    """
    _cmt_post_no_session(
        "/mobile/v3/login_step1",
        {"email": email},
        cmt_device_id,
    )


def cmt_login_step2(email: str, auth_code: str, cmt_device_id: str) -> dict:
    """
    POST /mobile/v3/login_step2 — complete CMT OTP login.

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/mobilesdk/core/internal/auth/service/model/LoginStep2Request.smali.
    Fields: email?, accountId?, mobile?, shortUserId?, authCode.
    Response: LoginStep2Response containing sessionId + UserProfile (accountId, shortUserId).

    Returns dict with keys: sessionId, accountId, shortUserId.
    """
    resp = _cmt_post_no_session(
        "/mobile/v3/login_step2",
        {"email": email, "authCode": auth_code},
        cmt_device_id,
    )
    session_id = resp.get("sessionId")
    if not session_id:
        raise SystemExit(f"Unexpected login_step2 response: {resp}")
    profile = resp.get("userProfile") or resp.get("UserProfile") or {}
    return {
        "sessionId": session_id,
        "accountId": profile.get("accountId") or profile.get("account_id"),
        "shortUserId": profile.get("shortUserId") or profile.get("short_user_id"),
    }


# ---------------------------------------------------------------------------
# CMT session refresh
# ---------------------------------------------------------------------------

def refresh_cmt_session(creds: dict) -> dict:
    """
    POST /mobile/v3/refresh_session — refresh a CMT session token in-place.

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/mobilesdk/core/internal/auth/service/model/SessionIdRefreshRequest.smali.
    Single field: authCode (current sessionId).
    Response field authCode = new sessionId.

    Updates creds dict in-place, saves to keychain, and returns updated creds.
    """
    from lemonade_unofficial.cmt import _cmt_headers  # avoid circular at module level
    url = f"{CMT_BASE}/mobile/v3/refresh_session"
    resp = session().post(
        url,
        json={"authCode": creds["cmt_session_id"]},
        headers=_cmt_headers(creds),
    )
    check(resp, "CMT refresh_session")
    result = resp.json()
    new_session_id = result.get("authCode")
    if not new_session_id:
        raise SystemExit(f"Unexpected refresh_session response: {result}")
    creds["cmt_session_id"] = new_session_id
    save_creds(creds)
    return creds
