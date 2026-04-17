"""Lemonade API helpers — dashboard, trips, billing, account data."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from lemonade._http import session, check
from lemonade.auth import APP_VERSION, save_creds

LEMONADE_MOBILE_BASE = "https://lime.lemonade.com/public/api/v1"


# ---------------------------------------------------------------------------
# Lemonade request headers
# ---------------------------------------------------------------------------

def _lemonade_headers(access_token: Optional[str] = None) -> dict:
    """
    Build Lemonade API request headers.

    Source: com.lemonadeinc.remote.data.api.client.NetworkClient (classes6.jar).
    NetworkClient.j(boolean) builds the default header map;
    NetworkClient.i() adds auth headers;
    NetworkClient$buildRequest$3 applies them to the Ktor request builder.
    """
    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    headers: dict = {
        "platform": "android",
        "client-version": APP_VERSION,
        "timezone": "America/New_York",
        "timestamp": ts,
        "Accept-Language": "en",
        "Content-Type": "application/json",
    }
    if access_token:
        headers["Authentication"] = access_token
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def _mobile_request(
    method: str,
    path: str,
    params: Optional[dict],
    body: Optional[dict],
    creds: dict,
    service_params: Optional[str] = None,
) -> dict:
    """
    Execute a Lemonade mobile API request.

    Source: hahaha.bf2.a() maps Request to HTTP:
      method==GET  → params become query params, body=null
      method!=GET  → params become request body, query params=null
    serviceParams defaults to "mobile-api" (hahaha.o84.b() / hahaha.k36.b()).
    Base URL for "mobile-api" serviceParams → lime.lemonade.com/public/api/v1.
    """
    url = f"{LEMONADE_MOBILE_BASE}/{path.lstrip('/')}"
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

def _scan_actions_for_trips(obj: object, depth: int = 0) -> Optional[dict]:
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
    if depth > 20:
        return None
    if isinstance(obj, dict):
        action_type = obj.get("type")
        if action_type == "TRIPS":
            return obj.get("metadata") or obj.get("data")
        # Recurse into known action containers
        for key in ("action", "metadata", "data", "dialog"):
            result = _scan_actions_for_trips(obj.get(key), depth + 1)
            if result is not None:
                return result
        # Bottom sheet items: metadata.items[].action
        if action_type == "TITLE_ACTIONS_BOTTOM_SHEET":
            items = (obj.get("metadata") or {}).get("items") or []
            for item in items:
                result = _scan_actions_for_trips(item.get("action"), depth + 1)
                if result is not None:
                    return result
        # Dialog actions: metadata.dialog.actions[]
        if action_type == "SHOW_DIALOG":
            actions = ((obj.get("metadata") or {}).get("dialog") or {}).get("actions") or []
            for act in actions:
                result = _scan_actions_for_trips(act, depth + 1)
                if result is not None:
                    return result
        # Scan all list values and key containers
        for key in (
            "actions", "items", "pages", "actionsData", "quickActionsData",
            "policiesData", "promotionsData", "quotesData", "itemActions",
            "pagesData", "data", "sections",
        ):
            result = _scan_actions_for_trips(obj.get(key), depth + 1)
            if result is not None:
                return result
    elif isinstance(obj, list):
        for item in obj:
            result = _scan_actions_for_trips(item, depth + 1)
            if result is not None:
                return result
    return None


def discover_trips_request(creds: dict) -> Optional[dict]:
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

    for page in pages:
        page_data = page.get("data")
        if not page_data:
            page_route = page.get("pageRoute")
            if page_route:
                try:
                    page_obj = fetch_page(page_route, creds)
                    page_data = page_obj.get("data") or page_obj
                except SystemExit:
                    continue
        result = _scan_actions_for_trips(page_data)
        if result is not None:
            return result

    return None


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
    import calendar

    request_info = car_trips_metadata.get("requestInfo") or {}
    request = request_info.get("request") or {}
    initial_params = request_info.get("initialFilteringParams") or {}

    method = (request.get("method") or "GET").upper()
    path = request.get("path") or ""
    service_params = request.get("serviceParams")
    base_params = dict(request.get("params") or {})

    merged = {**base_params, **initial_params}
    first_day = f"{year:04d}-{month:02d}-01"
    last_day = f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"
    merged["startDate"] = first_day
    merged["endDate"] = last_day

    if method == "GET":
        return _mobile_request("GET", path, merged, None, creds, service_params)
    else:
        return _mobile_request(method, path, None, merged, creds, service_params)


# ---------------------------------------------------------------------------
# Billing / statements
# ---------------------------------------------------------------------------

def fetch_billing_details(creds: dict) -> dict:
    """
    GET /public/api/v1/billing/details

    Confirmed from DEX string extraction (classes4.dex) and
    _work/lemonade/billing_details.json (UI-scraped sample).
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

def sync_trips(creds: dict, output_dir: Path, year: int, month: int) -> None:
    """
    Download CarTripsDto for one month and write to <output_dir>/trips/<yyyy-mm>.json.

    Overwrites on each run — the response is the current server view for the range.

    Source: CarTripsDto model — com.lemoandeinc.model.cartrips.CarTripsDto (classes6.jar).
    Sections → trips with id, details, stops, trailingDetail per trip.
    """
    trips_dir = output_dir / "trips"
    trips_dir.mkdir(parents=True, exist_ok=True)

    car_trips = discover_trips_request(creds)
    if car_trips is None:
        raise SystemExit(
            "No TRIPS action found in dashboard/page responses. "
            "The server may not expose the Trips feature for this session/state."
        )

    data = fetch_trips_for_month(car_trips, year, month, creds)
    out = trips_dir / f"{year:04d}-{month:02d}.json"
    out.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    sections = data.get("sections") or []
    trip_count = sum(len(s.get("trips") or []) for s in sections)
    print(f"trips: wrote {out} ({trip_count} trips)")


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

    Endpoints confirmed from DEX string extraction of classes4.dex.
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
