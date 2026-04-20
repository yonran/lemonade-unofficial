"""CMT (Cambridge Mobile Telematics) API helpers."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from lemonade_unofficial._http import session, check
from lemonade_unofficial.auth import CMT_API_KEY, CMT_BASE, APP_VERSION, SDK_VERSION, refresh_cmt_session, save_creds
from lemonade_unofficial.storage import write_current_json_with_snapshot, write_json_if_changed


# ---------------------------------------------------------------------------
# CMT headers
# ---------------------------------------------------------------------------

def _cmt_headers(creds: dict) -> dict:
    """
    Build required CMT request headers.

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/PassThruRequester$CmtRequestBuilder.smali.
    Headers: X-Cmt-Api-Key, X-Cmt-Deviceid, X-Cmt-Version, X-Cmt-Locale, X-Cmt-Session-id.
    """
    return {
        "X-Cmt-Api-Key": CMT_API_KEY,
        "X-Cmt-Deviceid": creds["cmt_device_id"],
        "X-Cmt-Version": f"{APP_VERSION}/android/{SDK_VERSION}",
        "X-Cmt-Locale": "en_US",
        "X-Cmt-Session-id": creds["cmt_session_id"],
    }


def _cmt_get(path: str, params: Optional[dict], creds: dict) -> dict:
    url = f"{CMT_BASE}{path}"
    resp = session().get(url, params=params, headers=_cmt_headers(creds))
    check(resp, f"CMT {path}")
    return resp.json()


# ---------------------------------------------------------------------------
# Drive list
# ---------------------------------------------------------------------------

def get_profile(creds: dict) -> dict:
    """
    GET /mobile/v3/get_profile

    Source: com.cmtelematics.sdk.internal.profile.ProfileManagerImpl.getProfile(...)
    calls PassThruRequester.get("/mobile/v3/get_profile", ...). The same endpoint
    was observed in app_react_okhttp_cache after opening the Android Trips screen.
    """
    return _cmt_get("/mobile/v3/get_profile", None, creds)


def get_user_summary(creds: dict) -> dict:
    """
    GET /mobile/v3/get_user_summary

    Source: com.cmtelematics.sdk.TripManager.onTripsChanged(...) calls
    PassThruRequester.get(context).get("/mobile/v3/get_user_summary", ...).
    The same endpoint was observed in app_react_okhttp_cache after opening the
    Android Trips screen.
    """
    return _cmt_get("/mobile/v3/get_user_summary", None, creds)


def get_drive_list(creds: dict, processing_sequence: int = 0) -> dict:
    """
    GET /mobile/v3/get_drive_list?processing_sequence=N

    Returns drives processed after sequence N. Source:
    com.cmtelematics.sdk.FetchNewResultsWorker$GetDriveListTask.getPath() returns
    this path, and its constructor adds the processing_sequence parameter from
    AppServerUtil.getSequenceNumber("com.cmtelematics.drivewell.DRIVE_LIST_SEQUENCE").
    The same endpoint was observed in app_okhttp_cache after opening Trips.

    Drive entry fields (from cmt_drive_list_0.json):
      drive_id         UUID string — app-assigned; primary key
      id               integer — CMT internal row ID; immutable
      processing_sequence  integer — Unix timestamp (seconds) when CMT processed
      short_user_id    integer — immutable
      hide             bool — only mutable field
    """
    return _cmt_get(
        "/mobile/v3/get_drive_list",
        {"processing_sequence": processing_sequence},
        creds,
    )


# ---------------------------------------------------------------------------
# AWS token refresh
# ---------------------------------------------------------------------------

def get_aws_tokens(creds: dict) -> dict:
    """
    GET /mobile/v3/get_aws_tokens

    Source: apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/AppServerAwsTokensTask.smali;
    the path string "/mobile/v3/get_aws_tokens" appears in its constant pool.

    Response model: com.cmtelematics.sdk.types.AwsTokens
    (apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/types/AwsTokens.smali).
    Fields: accessKey→"access_key", secretKey→"secret_key",
            sessionToken→"session_token", expiration, createTs→"create_ts".
    AWS tokens are ephemeral — refreshed per-run, not stored in creds.
    """
    return _cmt_get("/mobile/v3/get_aws_tokens", None, creds)


def _write_json(path: Path, data: dict) -> None:
    write_json_if_changed(path, data)


def _write_current_json(path: Path, data: dict) -> bool:
    changed, _snapshot = write_current_json_with_snapshot(path, data)
    return changed


# ---------------------------------------------------------------------------
# AWS SigV4 signing (stdlib only)
# ---------------------------------------------------------------------------

def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_str: str, region: str, service: str) -> bytes:
    k_date = _sign(("AWS4" + secret_key).encode(), date_str)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    return _sign(k_service, "aws4_request")


def _sigv4_headers(
    method: str,
    host: str,
    path: str,
    query: str,
    access_key: str,
    secret_key: str,
    session_token: str,
    region: str = "us-east-1",
    service: str = "s3",
    payload: bytes = b"",
) -> dict:
    """Build AWS SigV4 Authorization header dict for a request."""
    now = datetime.now(tz=timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_str = now.strftime("%Y%m%d")

    payload_hash = hashlib.sha256(payload).hexdigest()

    signed_headers_list = ["host", "x-amz-content-sha256", "x-amz-date", "x-amz-security-token"]
    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
        f"x-amz-security-token:{session_token}\n"
    )
    signed_headers = ";".join(signed_headers_list)

    canonical_request = "\n".join([
        method,
        path,
        query,
        canonical_headers,
        signed_headers,
        payload_hash,
    ])

    credential_scope = f"{date_str}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ])

    sig_bytes = hmac.new(
        _signing_key(secret_key, date_str, region, service),
        string_to_sign.encode(),
        hashlib.sha256,
    ).hexdigest()

    auth = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={sig_bytes}"
    )
    return {
        "Authorization": auth,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "x-amz-security-token": session_token,
    }


# ---------------------------------------------------------------------------
# S3 download helpers
# ---------------------------------------------------------------------------

_S3_BUCKET = "cmt-prod-mobile-results"
_S3_REGION = "us-east-1"
_S3_HOST = f"{_S3_BUCKET}.s3.amazonaws.com"


def _s3_list_prefix(prefix: str, aws: dict) -> list:
    """
    List S3 keys under the user's CMT prefix.

    Source: com.cmtelematics.sdk.ma constructs <userSecret>/<driveId>.gz and
    uses S3 listing before download; OneCmtSecretsProvider.getUserSecret()
    returns the logged-in CMT user id.

    Returns list of key strings from the listing. May be empty if CMT has not
    made objects accessible for this account.
    """
    prefix = prefix.rstrip("/") + "/"
    # Percent-encode the prefix for the query string
    encoded_prefix = prefix.replace("/", "%2F")
    query = f"list-type=2&prefix={encoded_prefix}"
    path = "/"
    sig_headers = _sigv4_headers(
        "GET", _S3_HOST, path, query,
        aws["access_key"], aws["secret_key"], aws["session_token"],
        region=_S3_REGION, service="s3",
    )
    url = f"https://{_S3_HOST}/?{query}"
    resp = session().get(url, headers=sig_headers)
    if (resp.status_code or 0) >= 400:
        # 403 is expected when CMT hasn't granted access; not fatal
        return []
    import xml.etree.ElementTree as ET
    root = ET.fromstring(resp.text or "")
    ns = {"s3": "http://s3.amazonaws.com/2006-03-01"}
    return [k.text for k in root.findall(".//s3:Key", ns) if k.text]


def _percent_encode(s: str) -> str:
    """Percent-encode a string for use in a URL path (encodes all non-unreserved chars)."""
    safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    return "".join(c if c in safe else f"%{ord(c):02X}" for c in s)


def download_drive_detail(
    drive_id: str,
    prefix: str,
    aws: dict,
    dest: Path,
    listed_keys: Optional[set] = None,
) -> bool:
    """
    Download <cmt_user_id>/<drive_id>.gz from S3 if the key appears in the listing.

    Returns True if downloaded, False if the key was not listed (skip).
    The .gz file is immutable once uploaded — skip if dest already exists.
    """
    if dest.exists():
        return False
    prefix = prefix.rstrip("/") + "/"
    if listed_keys is None:
        listed_keys = set(_s3_list_prefix(prefix, aws))
    target_key = f"{prefix}{drive_id}.gz"
    if target_key not in listed_keys:
        return False
    encoded_key = _percent_encode(target_key)
    path = f"/{encoded_key}"
    sig_headers = _sigv4_headers(
        "GET", _S3_HOST, path, "",
        aws["access_key"], aws["secret_key"], aws["session_token"],
        region=_S3_REGION, service="s3",
    )
    url = f"https://{_S3_HOST}/{encoded_key}"
    resp = session().get(url, headers=sig_headers)
    check(resp, f"S3 {target_key}")
    content = resp.content
    assert isinstance(content, bytes), f"unexpected S3 content type: {type(content)}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    return True


def _cmt_s3_prefix_candidates(creds: dict) -> list:
    candidates = []
    for key in ("cmt_user_secret", "cmt_short_user_id", "cmt_account_id"):
        value = creds.get(key)
        if value is None or value == "":
            continue
        prefix = str(value).rstrip("/") + "/"
        if prefix not in candidates:
            candidates.append(prefix)
    return candidates


def _local_drive_ids(trips_dir: Path) -> list:
    drive_ids = []
    for path in sorted(trips_dir.glob("*.json")):
        try:
            drive = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(drive, dict):
            continue
        drive_id = drive.get("drive_id")
        if drive_id and drive_id not in drive_ids:
            drive_ids.append(drive_id)
    return drive_ids


def _download_available_s3_details(creds: dict, trips_dir: Path) -> int:
    prefixes = _cmt_s3_prefix_candidates(creds)
    drive_ids = _local_drive_ids(trips_dir)
    if not prefixes or not drive_ids:
        return 0

    try:
        aws = get_aws_tokens(creds)
    except SystemExit:
        return 0
    if not aws.get("access_key"):
        return 0

    downloaded = 0
    for prefix in prefixes:
        listed = set(_s3_list_prefix(prefix, aws))
        if not listed:
            continue
        for drive_id in drive_ids:
            gz_path = trips_dir / f"{drive_id}.gz"
            try:
                if download_drive_detail(drive_id, prefix, aws, gz_path, listed):
                    downloaded += 1
            except Exception:
                pass  # S3 detail objects are best-effort and may disappear/deny.
    return downloaded


# ---------------------------------------------------------------------------
# High-level sync
# ---------------------------------------------------------------------------

def sync_cmt_trips(creds: dict, output_dir: Path) -> None:
    """
    Fetch the CMT endpoints used by the Android app and incrementally sync
    drive list entries plus any available S3 detail objects.

    Raw CMT endpoint outputs, with content-addressed snapshots under cmt/_snapshots:
      cmt/profile.json       → /mobile/v3/get_profile
      cmt/user_summary.json  → /mobile/v3/get_user_summary
      cmt/drive_list.json    → /mobile/v3/get_drive_list?processing_sequence=N

    Drive update logic:
      <drive_id>.json  doesn't exist           → Write
      <drive_id>.json  exists, hide unchanged  → Skip
      <drive_id>.json  exists, hide changed    → Overwrite
      <drive_id>.gz    listed in S3 & missing  → Fetch and write
      <drive_id>.gz    exists                  → Skip (immutable once uploaded)
    """
    cmt_dir = output_dir / "cmt"
    trips_dir = output_dir / "trips"
    cmt_dir.mkdir(parents=True, exist_ok=True)
    trips_dir.mkdir(parents=True, exist_ok=True)

    # Try session refresh first (best-effort)
    try:
        creds = refresh_cmt_session(creds)
    except SystemExit:
        pass  # Continue with current session if refresh fails

    profile = get_profile(creds)
    user_summary = get_user_summary(creds)
    processing_sequence = creds.get("cmt_processing_sequence", 0)
    result = get_drive_list(creds, processing_sequence)

    _write_current_json(cmt_dir / "profile.json", profile)
    _write_current_json(cmt_dir / "user_summary.json", user_summary)
    _write_current_json(cmt_dir / "drive_list.json", result)

    creds_changed = False
    profile_short_user_id = profile.get("short_user_id") or profile.get("shortUserId")
    if profile_short_user_id is not None and creds.get("cmt_short_user_id") != profile_short_user_id:
        creds["cmt_short_user_id"] = profile_short_user_id
        creds_changed = True
    profile_account_id = profile.get("account_id") or profile.get("accountId")
    if profile_account_id is not None and creds.get("cmt_account_id") != profile_account_id:
        creds["cmt_account_id"] = profile_account_id
        creds_changed = True

    drives = result.get("drives", [])
    new_seq = result.get("processing_sequence", processing_sequence)

    wrote = skipped = updated = 0
    for drive in drives:
        drive_id = drive.get("drive_id") or str(drive.get("id"))
        json_path = trips_dir / f"{drive_id}.json"

        if json_path.exists():
            existing = json.loads(json_path.read_text())
            if existing.get("hide") == drive.get("hide"):
                skipped += 1
                continue
            updated += 1
        else:
            wrote += 1

        _write_json(json_path, drive)

    downloaded = _download_available_s3_details(creds, trips_dir)

    # Advance the cursor only when the server returned a new sequence
    if new_seq and new_seq != processing_sequence:
        creds["cmt_processing_sequence"] = new_seq
        save_creds(creds)
    elif creds_changed:
        save_creds(creds)

    print(
        f"cmt-trips: {len(drives)} drives fetched — "
        f"{wrote} new, {updated} updated, {skipped} skipped, "
        f"{downloaded} details downloaded"
    )
