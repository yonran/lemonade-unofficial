import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from argparse import Namespace
from typing import Any, cast
from unittest import mock

from keyring.errors import KeyringError

from lemonade_unofficial import _http, cli
from lemonade_unofficial import auth


class CliHttpTests(unittest.TestCase):
    def test_cli_rejects_partial_range(self):
        parser = cli._build_parser()
        args = parser.parse_args(["trips", "--from", "2026-01"])
        err = io.StringIO()
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value={}), redirect_stderr(err):
            self.assertEqual(cli.cmd_trips(args), 1)
        self.assertIn("--from and --to", err.getvalue())

    def test_cli_month_calls_single_month_sync(self):
        parser = cli._build_parser()
        args = parser.parse_args(["trips", "--month", "2026-04"])
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value={}), \
             mock.patch("lemonade_unofficial.api.sync_trips") as sync:
            self.assertEqual(cli.cmd_trips(args), 0)
        _, kwargs = sync.call_args
        self.assertEqual(kwargs["months"], [(2026, 4)])
        self.assertIsNone(kwargs["stop_after_empty"])
        self.assertFalse(kwargs["refresh_routes"])

    def test_cli_refresh_trip_routes_flag_reaches_sync(self):
        parser = cli._build_parser()
        args = parser.parse_args(["trips", "--month", "2026-04", "--refresh-trip-routes"])
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value={}), \
             mock.patch("lemonade_unofficial.api.sync_trips") as sync:
            self.assertEqual(cli.cmd_trips(args), 0)
        _, kwargs = sync.call_args
        self.assertTrue(kwargs["refresh_routes"])

    def test_export_runs_all_available_syncs_with_trip_month(self):
        parser = cli._build_parser()
        args = parser.parse_args(["export", "--month", "2026-04", "--output-dir", "/tmp/out"])
        creds = {"lemonade_access_token": "tok", "cmt_device_id": "dev", "cmt_session_id": "cmt"}
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value=creds), \
             mock.patch("lemonade_unofficial.api.sync_account") as account, \
             mock.patch("lemonade_unofficial.api.sync_statements") as statements, \
             mock.patch("lemonade_unofficial.api.sync_trips") as trips, \
             mock.patch("lemonade_unofficial.cmt.sync_cmt_trips") as cmt, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_export(args), 0)

        account.assert_called_once()
        statements.assert_called_once()
        cmt.assert_called_once()
        _, kwargs = trips.call_args
        self.assertEqual(kwargs["months"], [(2026, 4)])
        self.assertIsNone(kwargs["stop_after_empty"])
        self.assertFalse(kwargs["refresh_routes"])

    def test_export_skips_cmt_when_cmt_credentials_missing(self):
        parser = cli._build_parser()
        args = parser.parse_args(["export", "--output-dir", "/tmp/out"])
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value={"lemonade_access_token": "tok"}), \
             mock.patch("lemonade_unofficial.api.sync_account"), \
             mock.patch("lemonade_unofficial.api.sync_statements"), \
             mock.patch("lemonade_unofficial.api.sync_trips"), \
             mock.patch("lemonade_unofficial.cmt.sync_cmt_trips") as cmt, \
             redirect_stdout(io.StringIO()), \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.cmd_export(args), 0)

        cmt.assert_not_called()
        self.assertIn("cmt-trips skipped", err.getvalue())

    def test_http_check_redacts_and_truncates_error_body(self):
        class Resp:
            status_code = 401
            text = (
                'Authorization: Bearer abc.def.ghi {"access_token":"secret-token",'
                '"session_id":"session-secret"}' + ("x" * 1000)
            )

        with self.assertRaises(SystemExit) as ctx:
            _http.check(cast(Any, Resp()), "label")
        message = str(ctx.exception)
        self.assertIn("label error 401", message)
        self.assertIn("Bearer <redacted>", message)
        self.assertIn("<truncated>", message)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("session-secret", message)

    def test_login_saves_lemonade_creds_before_cmt_failure(self):
        saved = []
        args = Namespace(email="u@example.com", channel="email", cmt_device_id=None, skip_cmt=False)
        with mock.patch("lemonade_unofficial.auth.load_creds", return_value={}), \
             mock.patch("lemonade_unofficial.auth.lemonade_presign", return_value="session"), \
             mock.patch("lemonade_unofficial.auth.lemonade_sign_in_otp", return_value="token"), \
             mock.patch("lemonade_unofficial.auth.cmt_login_step1", side_effect=SystemExit("cmt failed")), \
             mock.patch("lemonade_unofficial.auth.save_creds", side_effect=lambda creds: saved.append(dict(creds))), \
             mock.patch("builtins.input", return_value="123456"), \
             redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_login(args), 0)
        self.assertEqual(saved[0]["lemonade_access_token"], "token")
        self.assertEqual(saved[0]["lemonade_email"], "u@example.com")
        self.assertIn("cmt_device_id", saved[0])
        self.assertNotIn("cmt_session_id", saved[0])

    def test_login_skip_cmt_saves_only_lemonade_creds(self):
        saved = []
        args = Namespace(email="u@example.com", channel="email", cmt_device_id=None, skip_cmt=True)
        with mock.patch("lemonade_unofficial.auth.load_creds", return_value={}), \
             mock.patch("lemonade_unofficial.auth.lemonade_presign", return_value="session"), \
             mock.patch("lemonade_unofficial.auth.lemonade_sign_in_otp", return_value="token"), \
             mock.patch("lemonade_unofficial.auth.cmt_login_step1") as cmt_step1, \
             mock.patch("lemonade_unofficial.auth.save_creds", side_effect=lambda creds: saved.append(dict(creds))), \
             mock.patch("builtins.input", return_value="123456"), \
             redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_login(args), 0)
        cmt_step1.assert_not_called()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["lemonade_access_token"], "token")
        self.assertNotIn("cmt_session_id", saved[0])

    def test_cmt_trips_reports_missing_cmt_session(self):
        parser = cli._build_parser()
        args = parser.parse_args(["cmt-trips", "--output-dir", "/tmp/out"])
        with mock.patch("lemonade_unofficial.auth.require_creds", return_value={"cmt_device_id": "dev"}):
            with self.assertRaises(SystemExit) as ctx:
                cli.cmd_cmt_trips(args)
        self.assertIn("Missing CMT credentials: cmt_session_id", str(ctx.exception))

    def test_save_creds_preserves_unspecified_secret_keys(self):
        saved = []
        with mock.patch("lemonade_unofficial.auth.load_config", return_value={"lemonade_email": "u@example.com"}), \
             mock.patch("lemonade_unofficial.auth.save_config", side_effect=saved.append), \
             mock.patch("keyring.get_password", return_value='{"lemonade_access_token": "tok"}'), \
             mock.patch("keyring.set_password") as set_password:
            auth.save_creds({"cmt_session_id": "cmt", "cmt_processing_sequence": 1})

        self.assertEqual(saved[0]["lemonade_email"], "u@example.com")
        self.assertEqual(saved[0]["cmt_processing_sequence"], 1)
        stored = set_password.call_args.args[2]
        self.assertIn('"lemonade_access_token": "tok"', stored)
        self.assertIn('"cmt_session_id": "cmt"', stored)

    def test_auth_status_reports_loaded_key_names_without_values(self):
        status = {
            "service": "svc",
            "account": "acct",
            "config_file": "/tmp/config.json",
            "config_exists": True,
            "config_error": None,
            "config_keys": ["cmt_device_id", "lemonade_email"],
            "keyring_backend": "Keyring",
            "keyring_raw_present": True,
            "keyring_error": None,
            "secret_keys": ["cmt_session_id", "lemonade_access_token"],
            "ready_for_trips": True,
            "ready_for_cmt_trips": True,
            "missing_trips_keys": [],
            "missing_cmt_trips_keys": [],
        }
        out = io.StringIO()
        with mock.patch("lemonade_unofficial.auth.inspect_credential_status", return_value=status), \
             redirect_stdout(out):
            self.assertEqual(cli.cmd_auth_status(Namespace()), 0)
        text = out.getvalue()
        self.assertIn("trips: yes", text)
        self.assertIn("lemonade_access_token", text)
        self.assertNotIn("secret-token-value", text)

    def test_auth_status_returns_nonzero_on_keychain_error(self):
        status = {
            "service": "svc",
            "account": "acct",
            "config_file": "/tmp/config.json",
            "config_exists": True,
            "config_error": None,
            "config_keys": ["lemonade_email"],
            "keyring_backend": "Keyring",
            "keyring_raw_present": False,
            "keyring_error": "KeyringError: Can't get password",
            "secret_keys": [],
            "ready_for_trips": False,
            "ready_for_cmt_trips": False,
            "missing_trips_keys": ["lemonade_access_token"],
            "missing_cmt_trips_keys": ["cmt_device_id", "cmt_session_id"],
        }
        out = io.StringIO()
        with mock.patch("lemonade_unofficial.auth.inspect_credential_status", return_value=status), \
             redirect_stdout(out):
            self.assertEqual(cli.cmd_auth_status(Namespace()), 1)
        self.assertIn("keychain error: KeyringError", out.getvalue())

    def test_require_creds_reports_keychain_error_without_traceback(self):
        with mock.patch("keyring.get_password", side_effect=KeyringError("no access")):
            with self.assertRaises(SystemExit) as ctx:
                auth.require_creds()
        self.assertIn("Cannot read credentials from keychain", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
