# lemonade-unofficial

Unofficial desktop export CLI for [Lemonade Insurance](https://www.lemonade.com/)
account data, reverse-engineered from Android app API behavior.

Purpose: the website (https://me.lemonade.com/) does not currently have any way
to view the historical or current bill, historical trips, or next payment date.
These data are only publicly exposed using the iOS and Android apps.
To look at these outside of the phone (e.g. to ask `claude` code to double check the bills),
we have to use the mobile API from the desktop.

Lemonade's car insurance product tracks driving behavior through two systems:

- **Lemonade mobile API** — the primary app backend. It serves the Trips screen
  (the list of recorded drives with scores and route maps) and all billing and
  account data.
- **CMT (Cambridge Mobile Telematics)** — a third-party telematics platform that
  Lemonade uses under the hood for raw driving data collection. CMT has its own
  authentication and exposes lower-level sensor data that is not shown in the
  Lemonade app UI.

This CLI can authenticate with both systems, export the Trips screen data with
per-trip route geometry, fetch CMT diagnostic data, and download billing and
account endpoints.

This is not a Lemonade-supported client. Treat exported data as private account
data and keep output directories out of source control.

## Install

Run without installing:

```sh
uvx --from git+https://github.com/yonran/lemonade-unofficial lemonade-unofficial --help
```

Or install permanently to get `lemonade-unofficial` on your PATH:

```sh
uv tool install git+https://github.com/yonran/lemonade-unofficial
lemonade-unofficial --help
```

The examples below use `lemonade-unofficial` for brevity; substitute
`uvx --from git+https://github.com/yonran/lemonade-unofficial lemonade-unofficial`
if you prefer not to install.

For development (editable install after cloning):

```sh
uv tool install -e .
```

## Login

Lemonade login uses the same OTP (one-time password) flow as the Android app:

```sh
lemonade-unofficial login --email you@example.com
```

By default the command also attempts CMT login using credentials derived from
your Lemonade account. CMT login may fail with `ACCOUNT_NOT_FOUND` on some
accounts; this does not prevent Trips exports, because the Trips screen data
comes from the Lemonade mobile API, not from CMT.

To skip CMT login and store only the Lemonade token:

```sh
lemonade-unofficial login --email you@example.com --skip-cmt
```

Check whether stored credentials are readable:

```sh
lemonade-unofficial auth-status
```

Secrets are stored in the OS keychain. Non-secret preferences are stored in the
platform config directory, for example on macOS:

```text
~/Library/Application Support/lemonade-insurance-cli/config.json
```

## Export Everything

Run the account, statements, Trips, and CMT diagnostic exports into one output
directory:

```sh
lemonade export --output-dir ~/lemonade-data
```

The command accepts the same Trips month bounds as `lemonade-unofficial trips`:

```sh
lemonade export --month 2026-04 --output-dir ~/lemonade-data
lemonade export --from 2026-01 --to 2026-04 --output-dir ~/lemonade-data
lemonade export --refresh-trip-routes --output-dir ~/lemonade-data
```

CMT diagnostics are skipped when CMT credentials are not loaded. The Lemonade
account, statements, and Trips exports still run.

## Trips

Fetch the Trips screen data (the list of recorded drives with scores and route
geometry) from the Lemonade mobile API:

```sh
lemonade-unofficial trips --output-dir ~/lemonade-data
```

Fetch a single month:

```sh
lemonade-unofficial trips --month 2026-04 --output-dir ~/lemonade-data
```

Fetch an inclusive range:

```sh
lemonade-unofficial trips --from 2026-01 --to 2026-04 --output-dir ~/lemonade-data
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

Lemonade does not return `ETag` or `Last-Modified` validators for the trips or
trip-route endpoints. For fast incremental exports, the CLI fetches month JSON
to discover new trips, then downloads only missing route files. Existing route
files are treated as archived unless you pass `--refresh-trip-routes`.

## CMT Diagnostics

CMT (Cambridge Mobile Telematics) stores raw telematics data independently of
Lemonade. This command exports your CMT profile, drive list, and any raw sensor
data files available via the CMT S3 prefix. It does not contain the Lemonade
trip cards or route maps shown in the app UI.

```sh
lemonade-unofficial cmt-trips --output-dir ~/lemonade-data
```

Outputs:

```text
<output>/cmt/profile.json
<output>/cmt/user_summary.json
<output>/cmt/drive_list.json
<output>/cmt/_snapshots/<endpoint>/<sha256>.json
<output>/trips/<drive_id>.json
<output>/trips/<drive_id>.gz        # only if listed by the allowed CMT S3 prefix
```

The `cmt/*.json` files are current-state convenience copies. Distinct versions
are preserved under `cmt/_snapshots/` so a later run does not discard older raw
endpoint responses.

## Billing And Account Data

```sh
lemonade-unofficial statements --output-dir ~/lemonade-data
lemonade-unofficial account --output-dir ~/lemonade-data
```

These use Lemonade mobile API headers and write raw JSON files under
`statements/` and `account/`. `lemonade-unofficial statements` follows the app's account
flow: it fetches the account screen, extracts the server-supplied Payments
History request, downloads `payment_history.json`, and saves each available
receipt PDF under `statements/receipts/`. Receipt downloads follow the app's
redirect to Icebox, but the final PDF is read as raw bytes so binary PDF data is
not text-decoded on the way to disk.

`account/*.json` and the current-state `statements/*.json` files keep their
stable filenames for easy inspection. Every distinct version is also copied to
`_snapshots/<endpoint>/<sha256>.json` before the current file is updated.

## Development

Run tests with:

```sh
python -m unittest discover
```

`pytest` is not required by the current test suite.

## API Documentation

The detailed API and disassembly-derived behavior is documented in
[`docs/api.md`](docs/api.md).
