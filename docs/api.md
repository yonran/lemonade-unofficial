# Lemonade Android API Notes

This document describes the API behavior implemented by this CLI. It is based
on local Android app disassembly, app cache inspection, and live request
replays. It intentionally excludes raw tokens, API keys, SQLCipher keys, and
other secrets.

The current emulation target is Lemonade Android `9.30.0`:

```text
versionName: 9.30.0
versionCode: 90300000
CMT SDK: cmt-sdk-v14.1.4-rc29174-a092c0e
```

Evidence citations throughout this document reference files under an
`apktool-9.30.0/` directory produced by disassembling the APK with
[apktool](https://apktool.org/). The APK lives under `/data/app/` which
requires root to read; a rooted device with `su` access is needed to pull it:

```sh
adb shell pm path com.lemonadeinc.lemonade   # find on-device APK path
adb shell su -c 'cp /data/app/.../base.apk /sdcard/lemonade-9.30.0.apk'
adb pull /sdcard/lemonade-9.30.0.apk
apktool d lemonade-9.30.0.apk -o apktool-9.30.0/
```

`smali_classes*/` subdirs contain the disassembled Dalvik bytecode; `res/`
contains decoded resources. This directory is not included in this repository.

Local evidence:

```text
apktool-9.30.0/apktool.yml:12
apktool-9.30.0/apktool.yml:13
apktool-9.30.0/res/values/strings.xml:1538
```

## Export Command

`lemonade export` is the high-level CLI entry point for a full local sync. It
runs these existing flows into one output directory:

```text
lemonade account
lemonade statements
lemonade trips
lemonade cmt-trips
```

The command accepts the same Trips range options as `lemonade trips`
(`--month`, or `--from` with `--to`) and the same route-refresh option
(`--refresh-trip-routes`). CMT diagnostics require `cmt_device_id` and
`cmt_session_id`; when those are missing, `export` skips only the CMT step and
still downloads the Lemonade account, statements, and Trips data.

## Base URLs

| System | URL |
| --- | --- |
| Lemonade monolith | `https://api.lemonade.com/api/v1` |
| Lemonade mobile API | `https://lime.lemonade.com/public/api/v1` |
| CMT | `https://lemonade-prod.cmtelematics.com` |
| CMT S3 bucket | `cmt-prod-mobile-results` |

## HTTP Transport

The Android app uses Ktor with OkHttp for the Lemonade mobile API. The CLI uses
the local `lemonade._http` session abstraction, currently backed by
`curl_cffi` with `chrome_android` impersonation. Live testing on 2026-04-19
showed that plain `urllib` still reaches Cloudflare but is blocked with `403`
Error 1010 / browser signature errors, while `curl_cffi` can fetch `GET
/account`, payment history, and receipt PDFs without corrupting response bytes.

Live OkHttp testing also showed that Lemonade requires:

```text
Authorization: Bearer <token>
```

with a space after `Bearer`.

## Lemonade Headers

`NetworkClient.j(boolean)` builds default mobile API headers. In the 9.30 smali,
`client-version` is populated from the platform object's version string.

Local evidence:

```text
apktool-9.30.0/smali_classes5/com/lemonadeinc/remote/data/api/client/NetworkClient.smali:1499
```

Headers sent by `lemonade.api._lemonade_headers()`:

| Header | Value |
| --- | --- |
| `platform` | `android` |
| `client-version` | `90300000` |
| `timezone` | local IANA timezone, defaulting to `America/Los_Angeles` |
| `timestamp` | ISO offset datetime |
| `Accept-Language` | `en` |
| `Content-Type` | `application/json` |
| `Authentication` | raw Lemonade access token |
| `Authorization` | `Bearer <access_token>` |

## Lemonade OTP Login

The app uses OTP login rather than a password login.

### Presign

```http
POST https://api.lemonade.com/api/v1/users/presign
Content-Type: application/json
```

Request:

```json
{
  "email": "user@example.com",
  "preferred_channel": "email"
}
```

`preferred_channel` may be `email` or `sms`.

Response:

```json
{
  "session_id": "<otp-session-id>",
  "channel": "email"
}
```

Model evidence:

```text
com.lemoandeinc.model.request.auth.PresignOtpRequest
com.lemoandeinc.model.auth.OtpChannel
```

### Sign In

```http
POST https://api.lemonade.com/api/v1/users/sign_in_otp
Content-Type: application/json
```

Request:

```json
{
  "session_id": "<otp-session-id>",
  "email": "user@example.com",
  "otp_code": "123456",
  "context": {}
}
```

Response model contains `access_token`; the CLI stores it as
`lemonade_access_token`.

Model evidence:

```text
com.lemoandeinc.model.request.auth.SignInOtpRequest
com.lemoandeinc.model.user.UserModel
```

## Dynamic Request Mapping

Lemonade server responses carry dynamic `Request` objects. The app maps those
to HTTP calls as follows:

| Request field | Behavior |
| --- | --- |
| `method == GET` | `params` become query params; body is null |
| `method != GET` | `params` become JSON body; query params are null |
| missing `serviceParams` | defaults to `mobile-api` |
| `serviceParams == mobile-api` | `https://lime.lemonade.com/public/api/v1` |
| `serviceParams == monolith` | `https://api.lemonade.com/api/v1` |

Local evidence:

```text
hahaha.bf2.a()
hahaha.o84.b()
hahaha.k36.b()
```

The CLI implements this in `lemonade.api._mobile_request()`.

## Dashboard And Page Discovery

The Trips entry point is not a static endpoint. The CLI must recover the
server-provided `TRIPS` action metadata.

1. Fetch `GET /public/api/v1/dashboard`.
2. Read `pagesData.pages[]`.
3. For each page whose `data` is absent, fetch `GET /public/api/v1/{pageRoute}`.
4. Recursively scan action containers for `Action.type == TRIPS`.
5. Use that action's `metadata` or `data` as the `CarTrips` object.

Known page endpoint:

```http
GET https://lime.lemonade.com/public/api/v1/car/page
```

Disassembly evidence:

```text
hahaha.nn2.a()                                  # dashboard
hahaha.nn2.b(pageRoute)                         # page data
HomePageViewModel$fetchPageData$1
ActionDeserializer$getModel$parseType$44        # TRIPS metadata as CarTrips
HomeActionHandler.d(...)
CarTripsActivity
CarTripsFragment
CarTripsViewModel.F0()
```

## Trips List Fetch

The `TRIPS` action contains:

```json
{
  "requestInfo": {
    "initialFilteringParams": {
      "startDate": "2026-04-01T00:00:00Z",
      "endDate": "2026-04-30T23:59:59Z"
    },
    "request": {
      "method": "GET",
      "path": "/trips/LCP428-0886-685"
    }
  }
}
```

The CLI fetches one month by copying `request.params`, merging
`initialFilteringParams`, and then replacing date bounds:

```text
startDate = YYYY-MM-01T00:00:00Z
endDate = YYYY-MM-last-dayT23:59:59Z
```

Observed request shape:

```http
GET https://lime.lemonade.com/public/api/v1/trips/LCP428-0886-685?startDate=2026-04-01T00:00:00Z&endDate=2026-04-30T23:59:59Z
```

The response is raw `CarTripsDto` and is written to:

```text
<output>/trips/YYYY-MM.json
```

Live checks on 2026-04-19 showed that Lemonade's `/trips/<policy>` and
`/trips/trip_route/<trip_id>` responses do not include `ETag`, `Last-Modified`,
`Cache-Control`, or `Expires` headers; only dynamic Cloudflare response headers
were present. The CLI therefore cannot use server-side conditional requests for
this API. It still compares local JSON before writing, so unchanged month files
are left untouched.

The response contains `sections[].trips[]` with trip IDs and app-visible fields
such as details, stops, time/duration labels, and trailing detail. The response
also contains root-level fields used by the route/details view, including:

| Field | Purpose |
| --- | --- |
| `tripRouteRequest` | dynamic request for route geometry |
| `initialLocation` | initial map location |
| `detailsAnalyticsParams` | details/route analytics |

Local model evidence:

```text
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/cartrips/CarTripsDto.smali:98
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/cartrips/CarTripsDto.smali:125
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/cartrips/CarTripsDto.smali:136
```

## Trip Route Fetch

Android 9.30 fetches the expanded trip map from the monthly response's
`tripRouteRequest`. It does not use CMT `get_drive_list` for the visible route
map.

Algorithm implemented by the CLI:

1. Read root `CarTripsDto.tripRouteRequest`.
2. Iterate unique `sections[].trips[].id` values.
3. Construct path by plain concatenation:

```text
tripRouteRequest.path + trip.id
```

4. Preserve `tripRouteRequest.params` and `serviceParams`.
5. Fetch the dynamic request and write raw `TripRouteDto`.

Observed request shape:

```json
{
  "method": "GET",
  "path": "/trips/trip_route/",
  "params": {
    "policyPublicId": "LCP428-0886-685"
  }
}
```

Observed URL shape:

```http
GET https://lime.lemonade.com/public/api/v1/trips/trip_route/<trip_id>?policyPublicId=LCP428-0886-685
```

Output:

```text
<output>/trip-routes/<trip_id>.json
```

For fast incremental exports, existing route files are treated as archived and
are not fetched again. The CLI still fetches month JSON so new trips can be
discovered. Pass `--refresh-trip-routes` to re-fetch existing routes and compare
their JSON before rewriting. This opt-in refresh is the slower verification path
because Lemonade does not expose route validators.

Disassembly evidence:

```text
apktool-9.30.0/smali_classes5/com/lemonade/carTrips/presentation/CarTripsViewModel.smali:963
apktool-9.30.0/smali_classes5/com/lemonade/carTrips/presentation/CarTripsViewModel$onTripViewed$1$1.smali:383
apktool-9.30.0/smali_classes5/com/lemonade/carTrips/data/repository/CarTripsRepositoryImpl.smali:115
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/cartrips/TripRouteDto.smali:1
apktool-9.30.0/smali_classes5/com/lemonade/carTrips/data/mapper/TripRouteRemoteMapper$mapTo$2.smali:260
```

`TripRouteRemoteMapper` maps `TripRouteDto.route[].location.lat/lng` to route
polyline points and optional `route[].marker.iconId` to markers.

## CMT Headers

CMT requests use:

| Header | Value |
| --- | --- |
| `X-Cmt-Api-Key` | static CMT API key extracted from app data |
| `X-Cmt-Deviceid` | CLI/device UUID |
| `X-Cmt-Version` | `9.30.0/android/cmt-sdk-v14.1.4-rc29174-a092c0e` |
| `X-Cmt-Locale` | `en_US` |
| `X-Cmt-Session-id` | CMT session ID, after login |

Local evidence:

```text
apktool-9.30.0/smali_classes3/com/cmtelematics/sdk/PassThruRequester$CmtRequestBuilder.smali:698
```

The live 9.30 device's `cmt_sdk_persisted.xml` had:

```text
app_version=9.30.0
server_base_url=https://lemonade-prod.cmtelematics.com
api_key length=32
api_key masked=7d6f749d...365684e6
api_key sha256=e72fb40f14e3281675266bbc8d8ef310fd7c139f19f30b7f9f86dea377c5b8eb
```

## CMT Login

The CLI includes the CMT OTP login paths, but this account has returned
`ACCOUNT_NOT_FOUND` for `/mobile/v3/login_step1` in live testing. Lemonade Trips
does not depend on CMT login.

### Step 1

```http
POST https://lemonade-prod.cmtelematics.com/mobile/v3/login_step1
```

Request:

```json
{
  "email": "user@example.com"
}
```

Model evidence:

```text
com.cmtelematics.mobilesdk.core.internal.auth.service.model.LoginStep1Request
```

### Step 2

```http
POST https://lemonade-prod.cmtelematics.com/mobile/v3/login_step2
```

Request:

```json
{
  "email": "user@example.com",
  "authCode": "123456"
}
```

Expected response includes `sessionId` and `userProfile`.

### Refresh

```http
POST https://lemonade-prod.cmtelematics.com/mobile/v3/refresh_session
```

Request:

```json
{
  "authCode": "<current-cmt-session-id>"
}
```

The response field `authCode` is the replacement session ID.

## CMT Trip Diagnostics

The Android app's cache showed these CMT reads after opening Trips:

```http
GET /mobile/v3/get_profile
GET /mobile/v3/get_user_summary
GET /mobile/v3/get_drive_list?processing_sequence=<stored sequence>
```

The CLI writes:

```text
<output>/cmt/profile.json
<output>/cmt/user_summary.json
<output>/cmt/drive_list.json
<output>/cmt/_snapshots/profile/<sha256>.json
<output>/cmt/_snapshots/user_summary/<sha256>.json
<output>/cmt/_snapshots/drive_list/<sha256>.json
<output>/trips/<drive_id>.json
```

`get_drive_list` is sparse low-level telematics data. It returned drive IDs,
processing sequences, user IDs, and hide flags, but not the app-visible Trips
cards or Lemonade route geometry.

The three raw CMT endpoint files are current-state convenience copies. The CLI
preserves every distinct response under `_snapshots/` before replacing the
current file, because profile, summary, and incremental drive-list responses can
change over time.

Disassembly/cache evidence:

```text
com.cmtelematics.sdk.FetchNewResultsWorker$GetDriveListTask
com.cmtelematics.sdk.GetDriveListTask
com.cmtelematics.sdk.internal.profile.ProfileManagerImpl.getProfile(...)
com.cmtelematics.sdk.TripManager.onTripsChanged(...)
```

Cache evidence was obtained by clearing the app cache on the device, logging
in, opening the Trips screen, then pulling the app data with root ADB:

```sh
adb shell su -c 'tar -cf /sdcard/lemonade-cache.tar -C /data/user/0/com.lemonadeinc.lemonade app_okhttp_cache app_react_okhttp_cache'
adb pull /sdcard/lemonade-cache.tar
tar -xf lemonade-cache.tar
```

The `app_okhttp_cache/` entries confirmed CMT `get_drive_list` requests;
`app_react_okhttp_cache/` entries confirmed `get_profile` and `get_user_summary`.

## CMT S3 Details

CMT has a best-effort S3 detail path:

```text
s3://cmt-prod-mobile-results/<cmt-user-id>/<drive_id>.gz
```

The app lists the allowed user prefix before attempting object downloads. The
CLI follows that rule:

1. Fetch `/mobile/v3/get_aws_tokens`.
2. List allowed prefix candidates.
3. Download `<drive_id>.gz` only if the key appears in the listing.

Live tests with fresh temporary AWS credentials returned an empty allowed
listing and `403` for guessed object keys. Therefore known `drive_id` values are
not enough to fetch `.gz` detail objects.

## Statements And Account Endpoints

Implemented Lemonade mobile API endpoints:

```http
GET /public/api/v1/account
GET /public/api/v1/billing/details
GET /public/api/v1/payments_history?carPolicies=...
POST /public/api/v1/payments_history/receipts
GET /public/api/v1/users/user_settings
GET /public/api/v1/account/privacy_settings
GET /public/api/v1/dashboard/notifications
GET /public/api/v1/conversations/inbox
GET /public/api/v1/additional_parties
GET /public/api/v1/addons
GET /public/api/v1/scheduled_items
```

The CLI writes these as raw JSON under:

```text
<output>/statements/
<output>/account/
```

Current-state JSON files keep stable names for easy inspection. Distinct
versions are also stored under `_snapshots/<endpoint>/<sha256>.json`, and an
existing current file is snapshotted before being replaced. This applies to
`account/*.json`, `statements/billing_details.json`,
`statements/account.json`, `statements/payment_history_request.json`, and
`statements/payment_history.json`.

The payment-history entrypoint is not `billing/details`. In Lemonade Android
9.30.0 the app fetches `GET /account`; the account response contains a "Payments
History" item whose action is `openPaymentHistory` and whose `data.request`
points at `/payments_history` with the user's car policy ids.

Disassembly references:

- `hahaha.V3.a()` constructs `NetworkParams(path="account")` and decodes
  `com.lemoandeinc.model.account.AccountDto`.
- `com.lemoandeinc.model.common.Metadata$PaymentHistory` has a single serialized
  `request` field.
- `PaymentHistoryViewModel$fetchHistory$1` reads that request and passes it to
  `hahaha.Uz0`.
- `PaymentHistoryRepositoryImpl.a(request)` sends the dynamic request and
  decodes `com.lemoandeinc.model.common.PaymentHistoryDto`.

The live 9.30 account response showed:

```json
{
  "type": "openPaymentHistory",
  "data": {
    "request": {
      "method": "GET",
      "path": "/payments_history",
      "params": {
        "carPolicies": "..."
      },
      "serviceParams": {
        "name": "mobile-api"
      }
    }
  }
}
```

`PaymentHistoryDto.sections[].items[]` contains the historical rows shown by the
app. Each item can carry a downloadable URL action:

```json
{
  "type": "url",
  "data": {
    "downloadable": true,
    "fileExtension": "pdf",
    "dynamicUrl": {
      "method": "POST",
      "path": "payments_history/receipts",
      "params": {
        "policyId": "...",
        "productType": "Car",
        "userId": "...",
        "transactionId": "...",
        "invoiceId": "..."
      },
      "serviceParams": {
        "name": "mobile-api"
      }
    }
  }
}
```

Live testing confirmed the receipt POST returns `302` to
`https://icebox.lemonade.com/tokens/...`; following the redirect downloads a
`%PDF-1.7` file. The Icebox response must be read as raw bytes. A live
experiment on 2026-04-19 showed that allowing `tls-client` to follow this
redirect produced files whose PDF binary comment bytes were replaced with UTF-8
replacement characters (`ef bf bd`), making the PDFs unreadable even though
`file(1)` still recognized them as PDF 1.7. The CLI now stops at the
authenticated Lemonade `302`, reads the Icebox token URL with a byte-preserving
client, verifies the `%PDF-` header, and refetches existing receipt PDFs whose
headers contain replacement bytes. The primary HTTP backend was subsequently
changed from `tls-client` to `curl_cffi`; the explicit redirect handling remains
as a conservative guard for downloadable binary files.

The CLI therefore writes:

```text
<output>/statements/billing_details.json
<output>/statements/account.json
<output>/statements/payment_history_request.json
<output>/statements/payment_history.json
<output>/statements/_snapshots/<endpoint>/<sha256>.json
<output>/statements/receipts/*.pdf
<output>/statements/receipts/*.pdf.json
```

## Policy Documents Surface

Past payment statements were not found in account/billing responses. A separate
policy-document surface does exist in the app and should be treated separately
from `lemonade statements`.

Observed dashboard/page flow:

1. `GET /dashboard`, then `GET /car/page`.
2. The car page includes `policiesData.policies[].action` with
   `type: "view_policy"` and data `{ "policyId": "...", "product": "car" }`.
3. The legacy policy repository fetches `GET policies/%s` and decodes
   `com.lemoandeinc.model.underwriting.common.Policy`.
4. `Policy` can contain `additional_actions` and `additionalActionsData`; each
   menu action wraps a generic `Action`.
5. Policy menu clicks pass that generic `Action` through the same action
   dispatcher used elsewhere, so document downloads are expected to appear as
   URL/dynamic URL actions in the policy response.

Evidence:

```text
../_work/lemonade/okhttp_probe/page-car-page.json
apktool-9.30.0/smali_classes5/hahaha/YJ1.smali:374
apktool-9.30.0/smali_classes5/com/lemoandeinc/model/underwriting/common/Policy.smali:88
apktool-9.30.0/smali_classes5/com/lemoandeinc/model/underwriting/common/PolicyMenuAction.smali:138
apktool-9.30.0/smali_classes5/com/lemonadeinc/lemonade/ui/product/common/policy/BasePolicyActivity.smali:212
apktool-9.30.0/smali_classes5/com/lemonadeinc/lemonade/ui/product/common/policy/BasePolicyViewModel.smali:1175
```

Other product-specific PDF evidence exists but does not prove a car policy
document endpoint by itself:

```text
apktool-9.30.0/smali_classes5/com/lemoandeinc/model/home/HomePageActionType.smali:140
apktool-9.30.0/smali_classes5/com/lemoandeinc/model/underwriting/homeowner/PolicyPage.smali:280
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/common/Action$Type.smali:177
apktool-9.30.0/smali_classes3/com/lemoandeinc/model/common/Metadata$LegacyRentersGetPdf.smali:88
```

This is the next likely place to implement policy declarations or insurance ID
PDF export. It is not evidence of historical monthly billing statements.

## Credential Storage

Keychain secrets:

```text
lemonade_access_token
cmt_session_id
```

Plain config values:

```text
lemonade_email
cmt_device_id
cmt_account_id
cmt_short_user_id
cmt_processing_sequence
saved_at
```

Use:

```sh
lemonade auth-status
```

to see which credential keys are loaded.

## Current Gaps

- The CLI now fetches the monthly Trips list and raw per-trip route payloads
  when `tripRouteRequest` is present.
- If a future server state omits the `TRIPS` action from dashboard/page data,
  the CLI cannot synthesize it safely; it fails closed instead.
- CMT S3 `.gz` details remain best-effort and are only downloaded when the key
  appears in an allowed S3 listing.
- Payment history and receipt PDFs depend on the account-supplied dynamic
  request. If the account response omits `openPaymentHistory`, the CLI has no
  static fallback path.
