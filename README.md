# lemonade-insurance-cli

Unofficial desktop export CLI for Lemonade Insurance account data recovered from
the Android app API behavior. It can log in with Lemonade OTP, export the
Android Trips screen data, fetch per-trip route geometry, and download several
billing/account endpoints.

This is not a Lemonade-supported client. Treat exported data as private account
data and keep output directories out of source control.

## Install

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
```

The console script is:

```sh
.venv/bin/lemonade --help
```

## Login

Lemonade login uses the same OTP flow as the Android app:

```sh
.venv/bin/lemonade login --email you@example.com
```

By default the command also attempts CMT login. CMT login may fail with
`ACCOUNT_NOT_FOUND` for this account state; that does not block Lemonade Trips
exports because the visible Trips UI is fetched from Lemonade mobile API
requests, not from CMT `get_drive_list`.

To store only the Lemonade token:

```sh
.venv/bin/lemonade login --email you@example.com --skip-cmt
```

Check whether stored credentials are readable:

```sh
.venv/bin/lemonade auth-status
```

Secrets are stored in the OS keychain. Non-secret preferences are stored in the
platform config directory, for example on macOS:

```text
~/Library/Application Support/lemonade-insurance-cli/config.json
```

## Trips

Fetch the current Android Trips screen data and route geometry:

```sh
.venv/bin/lemonade trips --output-dir ~/lemonade-data
```

Fetch a single month:

```sh
.venv/bin/lemonade trips --month 2026-04 --output-dir ~/lemonade-data
```

Fetch an inclusive range:

```sh
.venv/bin/lemonade trips --from 2026-01 --to 2026-04 --output-dir ~/lemonade-data
```

Outputs:

```text
<output>/trips/YYYY-MM.json
<output>/trip-routes/<trip_id>.json
```

The month file is the raw `CarTripsDto` response. The route files are raw
`TripRouteDto` responses fetched with the Android 9.30 algorithm:

```text
tripRouteRequest.path + trip.id
```

## CMT Diagnostics

CMT data is separate from the Lemonade Trips UI. It can be useful for checking
low-level telematics state, but it does not contain the visible trip cards or
the current route-map API response.

```sh
.venv/bin/lemonade cmt-trips --output-dir ~/lemonade-data
```

Outputs:

```text
<output>/cmt/profile.json
<output>/cmt/user_summary.json
<output>/cmt/drive_list.json
<output>/trips/<drive_id>.json
<output>/trips/<drive_id>.gz        # only if listed by the allowed CMT S3 prefix
```

## Billing And Account Data

```sh
.venv/bin/lemonade statements --output-dir ~/lemonade-data
.venv/bin/lemonade account --output-dir ~/lemonade-data
```

These use Lemonade mobile API headers and write raw JSON files under
`statements/` and `account/`.

## Development

Run tests with:

```sh
.venv/bin/python -m unittest discover
```

`pytest` is not required by the current test suite.

## API Documentation

The detailed API and disassembly-derived behavior is documented in
[`docs/api.md`](docs/api.md).
