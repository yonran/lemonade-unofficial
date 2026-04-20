"""CLI entry point — argparse subcommands for Lemonade data export."""
from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _default_output_dir() -> Path:
    return Path.home() / "lemonade-data"


def _generate_device_id() -> str:
    """
    Generate a fresh CMT device ID for this CLI installation.

    Source: com.cmtelematics.mobilesdk.core.internal.appinfo.AppInfoManagerImpl.
    The class is obfuscated to `a` in the apktool smali output under
    apktool-9.30.0/smali_classes3/com/cmtelematics/mobilesdk/core/internal/appinfo/;
    the original class name is preserved in the Kotlin metadata annotation
    embedded in the dex bytecode, readable via `javap -verbose` after converting
    with dex2jar. The coroutine writes a random UUID into the Room `device_id`
    table on first run; format is uppercase, e.g. F2C97EA9-2281-BE66-2EC8-43BF81CA1536.
    The device ID is never registered with the server; it is sent as the
    X-Cmt-Deviceid header to identify the SDK instance.
    """
    return str(uuid.uuid4()).upper()


# ---------------------------------------------------------------------------
# login
# ---------------------------------------------------------------------------

def cmd_login(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import (
        load_creds,
        save_creds,
        lemonade_presign,
        lemonade_sign_in_otp,
        cmt_login_step1,
        cmt_login_step2,
    )

    existing = load_creds() or {}

    email = args.email or existing.get("lemonade_email") or input("Email: ").strip()
    cmt_device_id = args.cmt_device_id or existing.get("cmt_device_id") or _generate_device_id()

    # --- Lemonade OTP ---
    print(f"Sending Lemonade OTP to {email}...")
    session_id = lemonade_presign(email, channel=args.channel)
    lemonade_otp = input("Lemonade OTP code: ").strip()
    lemonade_token = lemonade_sign_in_otp(session_id, email, lemonade_otp)
    print("Lemonade login OK.")

    creds = {
        **existing,
        "lemonade_email": email,
        "lemonade_access_token": lemonade_token,
        "cmt_device_id": cmt_device_id,
        "saved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    creds.setdefault("cmt_processing_sequence", 0)
    save_creds(creds)
    print("Lemonade credentials saved.")

    if args.skip_cmt:
        return 0

    # --- CMT OTP ---
    print("Sending CMT OTP...")
    try:
        cmt_login_step1(email, cmt_device_id)
    except SystemExit as exc:
        print(
            "CMT login skipped after failure: "
            f"{exc}. Lemonade Trips credentials are saved.",
            file=sys.stderr,
        )
        return 0
    cmt_otp = input("CMT OTP code: ").strip()
    cmt_result = cmt_login_step2(email, cmt_otp, cmt_device_id)
    print("CMT login OK.")

    creds["cmt_session_id"] = cmt_result["sessionId"]
    if cmt_result.get("accountId"):
        creds["cmt_account_id"] = cmt_result["accountId"]
    if cmt_result.get("shortUserId") is not None:
        creds["cmt_short_user_id"] = cmt_result["shortUserId"]

    save_creds(creds)
    print("CMT credentials saved.")
    return 0


# ---------------------------------------------------------------------------
# auth-status
# ---------------------------------------------------------------------------

def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def cmd_auth_status(_args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import inspect_credential_status

    status = inspect_credential_status()
    print("Credential storage:")
    print(f"  config file: {status['config_file']}")
    print(f"  config exists: {_yes_no(status['config_exists'])}")
    print(f"  keychain service: {status['service']}")
    print(f"  keychain account: {status['account']}")
    print(f"  keychain backend: {status['keyring_backend']}")
    print(f"  keychain item present: {_yes_no(status['keyring_raw_present'])}")
    print("")
    print("Loaded key names:")
    print(f"  config: {', '.join(status['config_keys']) or '(none)'}")
    print(f"  keychain: {', '.join(status['secret_keys']) or '(none)'}")
    print("")
    print("Readiness:")
    print(f"  trips: {_yes_no(status['ready_for_trips'])}")
    if status["missing_trips_keys"]:
        print(f"    missing: {', '.join(status['missing_trips_keys'])}")
    print(f"  cmt-trips: {_yes_no(status['ready_for_cmt_trips'])}")
    if status["missing_cmt_trips_keys"]:
        print(f"    missing: {', '.join(status['missing_cmt_trips_keys'])}")

    errors = []
    if status["config_error"]:
        errors.append(f"config error: {status['config_error']}")
    if status["keyring_error"]:
        errors.append(f"keychain error: {status['keyring_error']}")
    if errors:
        print("")
        print("Errors:")
        for error in errors:
            print(f"  {error}")

    return 0 if status["ready_for_trips"] else 1


# ---------------------------------------------------------------------------
# trips
# ---------------------------------------------------------------------------

def _trip_month_args(args: argparse.Namespace) -> tuple[list[tuple[int, int]] | None, int | None, int]:
    from lemonade_unofficial.api import iter_month_range

    if args.month:
        if args.from_month or args.to_month:
            print("--month cannot be combined with --from/--to", file=sys.stderr)
            return None, None, 1
        try:
            dt = datetime.strptime(args.month, "%Y-%m")
        except ValueError:
            print(f"Invalid --month format '{args.month}'; expected YYYY-MM", file=sys.stderr)
            return None, None, 1
        months = [(dt.year, dt.month)]
        stop_after_empty = None
    elif args.from_month or args.to_month:
        if not (args.from_month and args.to_month):
            print("--from and --to must be provided together", file=sys.stderr)
            return None, None, 1
        try:
            start = datetime.strptime(args.from_month, "%Y-%m")
            end = datetime.strptime(args.to_month, "%Y-%m")
        except ValueError:
            print("Invalid month format; expected YYYY-MM", file=sys.stderr)
            return None, None, 1
        if (start.year, start.month) > (end.year, end.month):
            print("--from must be earlier than or equal to --to", file=sys.stderr)
            return None, None, 1
        months = list(iter_month_range(start.year, start.month, end.year, end.month))
        stop_after_empty = None
    else:
        months = None
        stop_after_empty = 12

    return months, stop_after_empty, 0


def cmd_trips(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import require_creds
    from lemonade_unofficial.api import sync_trips

    creds = require_creds()
    output_dir = Path(args.output_dir)
    months, stop_after_empty, error = _trip_month_args(args)
    if error:
        return error

    sync_trips(
        creds,
        output_dir,
        months=months,
        stop_after_empty=stop_after_empty,
        refresh_routes=args.refresh_trip_routes,
    )
    return 0


# ---------------------------------------------------------------------------
# cmt-trips
# ---------------------------------------------------------------------------

def cmd_cmt_trips(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import require_creds
    from lemonade_unofficial.cmt import sync_cmt_trips

    creds = require_creds()
    missing = [key for key in ("cmt_device_id", "cmt_session_id") if not creds.get(key)]
    if missing:
        raise SystemExit(
            "Missing CMT credentials: "
            + ", ".join(missing)
            + ". Run `lemonade login` or seed credentials from an Android app data pull."
        )
    output_dir = Path(args.output_dir)
    sync_cmt_trips(creds, output_dir)
    return 0


# ---------------------------------------------------------------------------
# statements
# ---------------------------------------------------------------------------

def cmd_statements(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import require_creds
    from lemonade_unofficial.api import sync_statements

    creds = require_creds()
    output_dir = Path(args.output_dir)
    sync_statements(creds, output_dir)
    return 0


# ---------------------------------------------------------------------------
# account
# ---------------------------------------------------------------------------

def cmd_account(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import require_creds
    from lemonade_unofficial.api import sync_account

    creds = require_creds()
    output_dir = Path(args.output_dir)
    sync_account(creds, output_dir)
    return 0


# ---------------------------------------------------------------------------
# export
# ---------------------------------------------------------------------------

def cmd_export(args: argparse.Namespace) -> int:
    from lemonade_unofficial.auth import require_creds
    from lemonade_unofficial.api import sync_account, sync_statements, sync_trips
    from lemonade_unofficial.cmt import sync_cmt_trips

    creds = require_creds()
    output_dir = Path(args.output_dir)
    months, stop_after_empty, error = _trip_month_args(args)
    if error:
        return error

    print("export: account")
    sync_account(creds, output_dir)
    print("export: statements")
    sync_statements(creds, output_dir)
    print("export: trips")
    sync_trips(
        creds,
        output_dir,
        months=months,
        stop_after_empty=stop_after_empty,
        refresh_routes=args.refresh_trip_routes,
    )

    missing_cmt = [key for key in ("cmt_device_id", "cmt_session_id") if not creds.get(key)]
    if missing_cmt:
        print(
            "export: cmt-trips skipped — missing "
            + ", ".join(missing_cmt)
            + ". Run `lemonade login` without --skip-cmt to enable CMT diagnostics.",
            file=sys.stderr,
        )
    else:
        print("export: cmt-trips")
        sync_cmt_trips(creds, output_dir)

    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lemonade",
        description="Unofficial Lemonade Insurance data export CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # login
    p_login = sub.add_parser("login", help="Authenticate and store credentials")
    p_login.add_argument("--email", help="Lemonade account email")
    p_login.add_argument(
        "--channel",
        choices=["email", "sms"],
        default="email",
        help="OTP delivery channel (default: email)",
    )
    p_login.add_argument(
        "--cmt-device-id",
        dest="cmt_device_id",
        help="CMT device ID (auto-generated UUID if omitted; reused from saved creds on re-login)",
    )
    p_login.add_argument(
        "--skip-cmt",
        action="store_true",
        help="Only store Lemonade credentials; skip CMT OTP login",
    )
    p_login.set_defaults(func=cmd_login)

    # auth-status
    p_auth_status = sub.add_parser(
        "auth-status",
        help="Check whether stored credential keys are loaded and ready",
    )
    p_auth_status.set_defaults(func=cmd_auth_status)

    # trips
    p_trips = sub.add_parser(
        "trips",
        help="Download the Lemonade app Trips screen data (CarTripsDto)",
        description=(
            "Download Trips data. By default, scans backward from the current "
            "month until 12 consecutive empty months are returned."
        ),
    )
    p_trips.add_argument(
        "--output-dir",
        default=str(_default_output_dir()),
        help="Output directory (default: ~/lemonade-data)",
    )
    p_trips.add_argument(
        "--month",
        metavar="YYYY-MM",
        help="Fetch one month only",
    )
    p_trips.add_argument(
        "--from",
        dest="from_month",
        metavar="YYYY-MM",
        help="First month for a bounded export; requires --to",
    )
    p_trips.add_argument(
        "--to",
        dest="to_month",
        metavar="YYYY-MM",
        help="Last month for a bounded export; requires --from",
    )
    p_trips.add_argument(
        "--refresh-trip-routes",
        action="store_true",
        help="Re-fetch route JSON even when <output>/trip-routes/<trip_id>.json already exists",
    )
    p_trips.set_defaults(func=cmd_trips)

    # cmt-trips
    p_cmt = sub.add_parser(
        "cmt-trips",
        help="Fetch CMT profile, summary, drive list, and listed S3 detail files",
    )
    p_cmt.add_argument(
        "--output-dir",
        default=str(_default_output_dir()),
        help="Output directory (default: ~/lemonade-data)",
    )
    p_cmt.set_defaults(func=cmd_cmt_trips)

    # statements
    p_stmt = sub.add_parser("statements", help="Download billing details and payment history")
    p_stmt.add_argument(
        "--output-dir",
        default=str(_default_output_dir()),
        help="Output directory (default: ~/lemonade-data)",
    )
    p_stmt.set_defaults(func=cmd_statements)

    # account
    p_acct = sub.add_parser("account", help="Download all personal account data")
    p_acct.add_argument(
        "--output-dir",
        default=str(_default_output_dir()),
        help="Output directory (default: ~/lemonade-data)",
    )
    p_acct.set_defaults(func=cmd_account)

    # export
    p_export = sub.add_parser(
        "export",
        help="Download account, statements, Trips, and available CMT diagnostics",
        description=(
            "Run the account, statements, trips, and cmt-trips exports into one "
            "output directory. CMT diagnostics are skipped if CMT credentials "
            "are not loaded."
        ),
    )
    p_export.add_argument(
        "--output-dir",
        default=str(_default_output_dir()),
        help="Output directory (default: ~/lemonade-data)",
    )
    p_export.add_argument(
        "--month",
        metavar="YYYY-MM",
        help="Fetch one Trips month only",
    )
    p_export.add_argument(
        "--from",
        dest="from_month",
        metavar="YYYY-MM",
        help="First Trips month for a bounded export; requires --to",
    )
    p_export.add_argument(
        "--to",
        dest="to_month",
        metavar="YYYY-MM",
        help="Last Trips month for a bounded export; requires --from",
    )
    p_export.add_argument(
        "--refresh-trip-routes",
        action="store_true",
        help="Re-fetch route JSON even when <output>/trip-routes/<trip_id>.json already exists",
    )
    p_export.set_defaults(func=cmd_export)

    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except SystemExit as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nAborted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
