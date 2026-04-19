"""Lemonade API helpers — dashboard, trips, billing, account data."""
from __future__ import annotations

import json
import calendar
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from lemonade._http import session, check
from lemonade.auth import APP_VERSION_CODE

LEMONADE_MOBILE_BASE = "https://lime.lemonade.com/public/api/v1"
LEMONADE_MONOLITH_BASE = "https://api.lemonade.com/api/v1"


def _local_timezone_name() -> str:
    """
    Best-effort mirror of Android TimeZone.getDefault().getID().

    Python's stdlib does not expose the local IANA zone consistently on every
    platform. Honor TZ when present; otherwise use the timezone observed on the
    test phone/workstation for this account.
    """
    return os.environ.get("TZ") or "America/Los_Angeles"


# ---------------------------------------------------------------------------
# Lemonade request headers
# ---------------------------------------------------------------------------

def _lemonade_headers(access_token: Optional[str] = None) -> dict:
    """
    Build Lemonade API request headers.

    Source: apktool-9.30.0/smali_classes5/com/lemonadeinc/remote/data/api/client/NetworkClient.smali.
    NetworkClient.j(boolean) builds the default header map;
    NetworkClient.i() adds auth headers;
    NetworkClient$buildRequest$3 applies them to the Ktor request builder.
    NetworkModule.e(userAgent) sets client-version from Android versionCode
    (`pf1.a(context)`) and timezone from TimeZone.getDefault().getID().
    """
    local_now = datetime.now().astimezone()
    ts = local_now.isoformat(timespec="seconds")
    headers: dict = {
        "platform": "android",
        "client-version": APP_VERSION_CODE,
        "timezone": _local_timezone_name(),
        "timestamp": ts,
        "Accept-Language": "en",
        "Content-Type": "application/json",
    }
    if access_token:
        headers["Authentication"] = access_token
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def _compact_json(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    except TypeError:
        return repr(value)


def _service_base_url(service_params: object = None) -> str:
    """
    Resolve Lemonade ApiServices.ServiceParamsDto to a production base URL.

    Missing serviceParams defaults to mobile-api. Unknown non-empty values fail
    closed so dynamic app requests do not silently hit the wrong host.
    """
    if service_params is None or service_params == "":
        return LEMONADE_MOBILE_BASE

    text = _compact_json(service_params).lower()
    if "mobile-api" in text or "mobile_api" in text:
        return LEMONADE_MOBILE_BASE
    if "monolith" in text:
        return LEMONADE_MONOLITH_BASE
    raise SystemExit(f"Unknown Lemonade serviceParams: {_compact_json(service_params)[:240]}")


def _mobile_request(
    method: str,
    path: str,
    params: Optional[dict],
    body: Optional[dict],
    creds: dict,
    service_params: object = None,
) -> dict:
    """
    Execute a Lemonade mobile API request.

    Source: hahaha.bf2.a() maps Request to HTTP:
      method==GET  → params become query params, body=null
      method!=GET  → params become request body, query params=null
    serviceParams defaults to "mobile-api" (hahaha.o84.b() / hahaha.k36.b()).
    Base URL for "mobile-api" serviceParams → lime.lemonade.com/public/api/v1.
    """
    base_url = _service_base_url(service_params)
    url = f"{base_url}/{path.lstrip('/')}"
    headers = _lemonade_headers(creds.get("lemonade_access_token"))
    if method == "GET":
        resp = session().get(url, params=params, headers=headers)
    else:
        resp = session().execute_request(method, url, json=body, headers=headers)  # POST/PUT/PATCH/DELETE
    check(resp, f"Lemonade {method} {path}")
    return resp.json()


# ---------------------------------------------------------------------------
# Dashboard and page fetching
# ---------------------------------------------------------------------------

def fetch_dashboard(creds: dict) -> dict:
    """
    GET /public/api/v1/dashboard

    Source: hahaha.nn2.a() constructs NetworkParams(path="dashboard", ...);
    HomeRemoteDataSourceImpl$getHomeDashboard$2 calls nn2.a().
    Returns Home model containing pagesData.pages[].
    """
    return _mobile_request("GET", "dashboard", None, None, creds)


def fetch_page(page_route: str, creds: dict) -> dict:
    """
    GET /public/api/v1/{pageRoute}

    Source: HomePageViewModel$fetchPageData$1 calls ln2.c(pageRoute);
    HomeRemoteDataSourceImpl.c(pageRoute) launches getHomePageData$2;
    hahaha.nn2.b(pageRoute) constructs NetworkParams(path=pageRoute, method=GET,
    serviceParams=mobile-api, body=null, queryParams=null, withAuth=true).
    """
    return _mobile_request("GET", page_route, None, None, creds)


# ---------------------------------------------------------------------------
# TRIPS action discovery
# ---------------------------------------------------------------------------

def _scan_actions_for_trips(
    obj: Any,
    depth: int = 0,
    seen: Optional[set] = None,
) -> Optional[dict]:
    """
    Recursively scan a JSON-decoded object for an Action with type == "TRIPS".

    Returns the action's metadata/data dict, or None if not found.

    Source: HomeActionHandler.d(...) handles Action.type; ActionDeserializer parses
    TRIPS metadata as com.lemoandeinc.model.common.CarTrips.
    Recursive descent:
      TITLE_ACTIONS_BOTTOM_SHEET → metadata.items[].action
        (com.lemoandeinc.model.common.Metadata$ActionsBottomSheetData)
      SHOW_DIALOG → metadata.dialog.actions[]
        (com.lemoandeinc.model.common.Metadata$Dialog)
    """
    if depth > 40:
        return None
    if seen is None:
        seen = set()
    if isinstance(obj, (dict, list)):
        obj_id = id(obj)
        if obj_id in seen:
            return None
        seen.add(obj_id)
    if isinstance(obj, dict):
        action_type = obj.get("type")
        if str(action_type).upper() == "TRIPS":
            metadata = obj.get("metadata")
            if isinstance(metadata, dict):
                return metadata
            data = obj.get("data")
            if isinstance(data, dict) and isinstance(data.get("requestInfo"), dict):
                return data

        # Favor known action-bearing values first, then fall back to every value.
        priority_keys = ("action", "metadata", "data", "dialog", "actions", "items")
        for key in priority_keys:
            if key not in obj:
                continue
            result = _scan_actions_for_trips(obj[key], depth + 1, seen)
            if result is not None:
                return result
        for key, value in obj.items():
            if key in priority_keys:
                continue
            result = _scan_actions_for_trips(value, depth + 1, seen)
            if result is not None:
                return result
    elif isinstance(obj, list):
        for item in obj:
            result = _scan_actions_for_trips(item, depth + 1, seen)
            if result is not None:
                return result
    return None


def discover_trips_request(creds: dict) -> dict:
    """
    Walk the Lemonade dashboard and all page routes to find a TRIPS action.

    Algorithm from disassembly:
      1. GET /dashboard → Home.pagesData.pages[]
      2. For each page, fetch pageRoute if inline page.data is absent
      3. Recursively scan all action containers for Action.type == TRIPS
      4. Return CarTrips metadata dict (contains requestInfo.request and
         requestInfo.initialFilteringParams), or None if not found.

    Source: ActionDeserializer$getModel$parseType$44 parses TRIPS metadata as
    com.lemoandeinc.model.common.CarTrips; HomeActionHandler casts metadata to
    CarTrips and calls hahaha.uy2.I(activity, carTrips) → CarTripsActivity.
    """
    home = fetch_dashboard(creds)
    pages_data = home.get("pagesData") or {}
    pages = pages_data.get("pages") or []

    result = _scan_actions_for_trips(home)
    if result is not None:
        return result

    scanned_routes = []
    failed_routes = []

    for page in pages:
        page_data = page.get("data")
        page_route = page.get("pageRoute")
        if not page_data:
            if page_route:
                scanned_routes.append(page_route)
                try:
                    page_obj = fetch_page(page_route, creds)
                    page_data = page_obj.get("data") or page_obj
                except SystemExit as exc:
                    failed_routes.append(f"{page_route}: {exc}")
                    continue
        elif page_route:
            scanned_routes.append(page_route)
        result = _scan_actions_for_trips(page_data)
        if result is not None:
            return result

    detail = ""
    if scanned_routes:
        detail += f" Scanned routes: {', '.join(scanned_routes)}."
    if failed_routes:
        detail += f" Failed routes: {'; '.join(failed_routes)}."
    raise SystemExit(
        "No TRIPS action found in dashboard/page responses. "
        "The server may not expose the Trips feature for this session/state."
        + detail
    )


# ---------------------------------------------------------------------------
# Trips fetch
# ---------------------------------------------------------------------------

def fetch_trips_for_month(car_trips_metadata: dict, year: int, month: int, creds: dict) -> dict:
    """
    Fetch CarTripsDto for a given month using the server-supplied CarTrips.requestInfo.

    Source: CarTripsViewModel.G0() writes startDate and endDate;
    CarTripsViewModel$onFetchTrips$1 passes request + filtering params to hahaha.dg2.a();
    hahaha.dg2.a() merges params and calls CarTripsRepositoryImpl;
    CarTripsRepositoryImpl decodes response as com.lemoandeinc.model.cartrips.CarTripsDto.

    Merge algorithm (hahaha.dg2.a()):
      mergedParams = copy(request.params or {})
      mergedParams.update(initialFilteringParams)
      mergedParams["startDate"] = "YYYY-MM-DD"
      mergedParams["endDate"] = "YYYY-MM-DD"
    """
    request_info = car_trips_metadata.get("requestInfo")
    if not isinstance(request_info, dict):
        raise SystemExit("TRIPS action metadata is missing requestInfo")
    request = request_info.get("request")
    if not isinstance(request, dict):
        raise SystemExit("TRIPS requestInfo is missing request")
    initial_params = request_info.get("initialFilteringParams") or {}
    if not isinstance(initial_params, dict):
        raise SystemExit("TRIPS requestInfo.initialFilteringParams must be an object")

    method = (request.get("method") or "GET").upper()
    path = request.get("path")
    if not isinstance(path, str) or not path:
        raise SystemExit("TRIPS request is missing path")
    service_params = request.get("serviceParams")
    request_params = request.get("params") or {}
    if not isinstance(request_params, dict):
        raise SystemExit("TRIPS request.params must be an object")
    base_params = dict(request_params)

    merged = {**base_params, **initial_params}
    first_day = f"{year:04d}-{month:02d}-01T00:00:00Z"
    last_day = f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}T23:59:59Z"
    merged["startDate"] = first_day
    merged["endDate"] = last_day

    if method == "GET":
        return _mobile_request("GET", path, merged, None, creds, service_params)
    else:
        return _mobile_request(method, path, None, merged, creds, service_params)


def _month_label(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _previous_month(year: int, month: int) -> tuple:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _next_month(year: int, month: int) -> tuple:
    if month == 12:
        return year + 1, 1
    return year, month + 1


def iter_month_range(start_year: int, start_month: int, end_year: int, end_month: int) -> Iterable[tuple]:
    """Yield inclusive months in chronological order."""
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        yield year, month
        year, month = _next_month(year, month)


def count_trips(data: dict) -> int:
    sections = data.get("sections") or []
    return sum(len(s.get("trips") or []) for s in sections if isinstance(s, dict))


def _iter_trip_ids(data: dict) -> Iterable[str]:
    """Yield trip IDs from a CarTripsDto response."""
    sections = data.get("sections") or []
    for section in sections:
        if not isinstance(section, dict):
            continue
        trips = section.get("trips") or []
        for trip in trips:
            if not isinstance(trip, dict):
                continue
            trip_id = trip.get("id")
            if isinstance(trip_id, str) and trip_id:
                yield trip_id


def _route_path(base_path: str, trip_id: str) -> str:
    """
    Mirror CarTripsRepositoryImpl.getTripRoute: request.path + tripId.

    The observed 9.30.0 path ends with '/', but plain concatenation is the app
    behavior, so do not normalize by adding or removing slashes here.
    """
    return f"{base_path}{trip_id}"


def fetch_trip_route(trip_route_request: dict, trip_id: str, creds: dict) -> dict:
    """
    Fetch TripRouteDto for a trip using CarTripsDto.tripRouteRequest.

    Source: CarTripsRepositoryImpl.getTripRoute copies the server-provided
    Request with path = request.path + tripId, preserves params/serviceParams,
    and decodes the response as com.lemoandeinc.model.cartrips.TripRouteDto.
    """
    method = (trip_route_request.get("method") or "GET").upper()
    path = trip_route_request.get("path")
    if not isinstance(path, str) or not path:
        raise SystemExit("tripRouteRequest is missing path")
    params = trip_route_request.get("params") or {}
    if not isinstance(params, dict):
        raise SystemExit("tripRouteRequest.params must be an object")
    service_params = trip_route_request.get("serviceParams")
    body = trip_route_request.get("body")
    route_path = _route_path(path, trip_id)
    if method == "GET":
        return _mobile_request("GET", route_path, dict(params), None, creds, service_params)
    request_body = body if isinstance(body, dict) else dict(params)
    return _mobile_request(method, route_path, None, request_body, creds, service_params)


def _write_trips_month(trips_dir: Path, year: int, month: int, data: dict) -> int:
    out = trips_dir / f"{_month_label(year, month)}.json"
    out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    trip_count = count_trips(data)
    print(f"trips: wrote {out} ({trip_count} trips)")
    return trip_count


def _safe_trip_filename(trip_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in trip_id)


def fetch_and_write_trip_routes(data: dict, routes_dir: Path, creds: dict) -> tuple:
    """
    Fetch and write route JSON for every trip in a CarTripsDto response.

    Returns (written, failed, skipped).
    """
    trip_route_request = data.get("tripRouteRequest")
    trip_ids = list(dict.fromkeys(_iter_trip_ids(data)))
    if not trip_ids:
        return 0, 0, 0
    if not isinstance(trip_route_request, dict):
        print(f"trips: no tripRouteRequest in month response; skipped {len(trip_ids)} routes")
        return 0, 0, len(trip_ids)

    routes_dir.mkdir(parents=True, exist_ok=True)
    written = failed = 0
    for trip_id in trip_ids:
        out = routes_dir / f"{_safe_trip_filename(trip_id)}.json"
        try:
            route = fetch_trip_route(trip_route_request, trip_id, creds)
        except SystemExit as exc:
            failed += 1
            print(f"trips: route {trip_id} — error: {exc}")
            continue
        out.write_text(json.dumps(route, indent=2, sort_keys=True) + "\n")
        written += 1
    if written or failed:
        print(f"trips: routes — {written} written, {failed} failed")
    return written, failed, 0


# ---------------------------------------------------------------------------
# Billing / statements
# ---------------------------------------------------------------------------

def fetch_billing_details(creds: dict) -> dict:
    """
    GET /public/api/v1/billing/details

    Confirmed from DEX string extraction (classes4.dex) and a live fetch
    cross-checked against the Billing details screen in the app account menu,
    dumped with `adb exec-out uiautomator dump /dev/tty`.
    """
    return _mobile_request("GET", "billing/details", None, None, creds)


# ---------------------------------------------------------------------------
# Account data endpoints
# ---------------------------------------------------------------------------

_ACCOUNT_ENDPOINTS: list = [
    ("users/user_settings", "user_settings"),
    ("account/privacy_settings", "privacy_settings"),
    ("dashboard/notifications", "notifications"),
    ("conversations/inbox", "inbox"),
    ("additional_parties", "additional_parties"),
    ("addons", "addons"),
    ("scheduled_items", "scheduled_items"),
]


# ---------------------------------------------------------------------------
# High-level sync
# ---------------------------------------------------------------------------

def sync_trips(
    creds: dict,
    output_dir: Path,
    months: Optional[Iterable[tuple]] = None,
    stop_after_empty: Optional[int] = 12,
) -> None:
    """
    Download CarTripsDto month files to <output_dir>/trips/<yyyy-mm>.json and
    TripRouteDto files to <output_dir>/trip-routes/<trip_id>.json.

    Overwrites on each run — the response is the current server view for the range.

    Source: apktool-9.30.0/smali_classes3/com/lemoandeinc/model/cartrips/CarTripsDto.smali.
    Sections → trips with id, details, stops, trailingDetail per trip.
    """
    trips_dir = output_dir / "trips"
    routes_dir = output_dir / "trip-routes"
    trips_dir.mkdir(parents=True, exist_ok=True)

    car_trips = discover_trips_request(creds)

    total_trips = 0
    total_routes = 0
    failed_routes = 0
    skipped_routes = 0
    months_fetched = 0
    non_empty_months = 0
    consecutive_empty = 0
    stop_reason = "completed range"

    if months is None:
        now = datetime.now()
        year, month = now.year, now.month

        def month_iter() -> Iterable[tuple]:
            nonlocal year, month
            while True:
                yield year, month
                year, month = _previous_month(year, month)

        month_source = month_iter()
    else:
        month_source = months

    for year, month in month_source:
        data = fetch_trips_for_month(car_trips, year, month, creds)
        trip_count = _write_trips_month(trips_dir, year, month, data)
        routes_written, routes_failed, routes_skipped = fetch_and_write_trip_routes(
            data,
            routes_dir,
            creds,
        )
        months_fetched += 1
        total_trips += trip_count
        total_routes += routes_written
        failed_routes += routes_failed
        skipped_routes += routes_skipped
        if trip_count:
            non_empty_months += 1
            consecutive_empty = 0
        else:
            consecutive_empty += 1
            if stop_after_empty is not None and consecutive_empty >= stop_after_empty:
                stop_reason = f"{stop_after_empty} consecutive empty months"
                break

    print(
        "trips: summary — "
        f"{months_fetched} months fetched, {non_empty_months} non-empty, "
        f"{total_trips} trips, {total_routes} routes written, "
        f"{failed_routes} route failures, {skipped_routes} routes skipped, "
        f"stop reason: {stop_reason}"
    )


def sync_statements(creds: dict, output_dir: Path) -> None:
    """
    Download billing details and write payment files.

    Payment update logic:
      <payment_id>.json doesn't exist                 → Write
      exists, status is 'paid'                        → Skip (settled, immutable)
      exists, status is 'pending' or 'upcoming'       → Overwrite

    billing_details.json is always overwritten (current state).
    """
    statements_dir = output_dir / "statements"
    statements_dir.mkdir(parents=True, exist_ok=True)

    details = fetch_billing_details(creds)
    out = statements_dir / "billing_details.json"
    out.write_text(json.dumps(details, indent=2, sort_keys=True) + "\n")
    print(f"statements: wrote {out}")

    payments = (
        details.get("payments")
        or details.get("paymentHistory")
        or details.get("payment_history")
        or []
    )
    wrote = skipped = updated = 0
    for payment in payments:
        payment_id = payment.get("id") or payment.get("payment_id")
        if not payment_id:
            continue
        status = (payment.get("status") or "").lower()
        path = statements_dir / f"{payment_id}.json"
        if path.exists():
            if status == "paid":
                skipped += 1
                continue
            updated += 1
        else:
            wrote += 1
        path.write_text(json.dumps(payment, indent=2, sort_keys=True) + "\n")

    print(
        f"statements: {len(payments)} payments — "
        f"{wrote} new, {updated} updated, {skipped} skipped"
    )


def sync_account(creds: dict, output_dir: Path) -> None:
    """
    Download all personal account data endpoints.

    All are current-state — overwritten each run.

    Endpoints confirmed by searching the APK's dex files for endpoint strings
    with `rg -a 'billing/details|user_settings|privacy_settings|...' dex/`.
    Base URL: https://lime.lemonade.com/public/api/v1/ (mobile API).
    """
    account_dir = output_dir / "account"
    account_dir.mkdir(parents=True, exist_ok=True)

    for api_path, slug in _ACCOUNT_ENDPOINTS:
        try:
            data = _mobile_request("GET", api_path, None, None, creds)
        except SystemExit as exc:
            print(f"account: {slug} — error: {exc}")
            continue
        out = account_dir / f"{slug}.json"
        out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print(f"account: wrote {out}")
