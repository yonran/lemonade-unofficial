import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from argparse import Namespace
from typing import cast
from unittest import mock

from lemonade import _http, cli
from lemonade import auth
from tls_client.response import Response


class CliHttpTests(unittest.TestCase):
    def test_cli_rejects_partial_range(self):
        parser = cli._build_parser()
        args = parser.parse_args(["trips", "--from", "2026-01"])
        err = io.StringIO()
        with mock.patch("lemonade.auth.require_creds", return_value={}), redirect_stderr(err):
            self.assertEqual(cli.cmd_trips(args), 1)
        self.assertIn("--from and --to", err.getvalue())

    def test_cli_month_calls_single_month_sync(self):
        parser = cli._build_parser()
        args = parser.parse_args(["trips", "--month", "2026-04"])
        with mock.patch("lemonade.auth.require_creds", return_value={}), \
             mock.patch("lemonade.api.sync_trips") as sync:
            self.assertEqual(cli.cmd_trips(args), 0)
        _, kwargs = sync.call_args
        self.assertEqual(kwargs["months"], [(2026, 4)])
        self.assertIsNone(kwargs["stop_after_empty"])

    def test_http_check_redacts_and_truncates_error_body(self):
        class Resp:
            status_code = 401
            text = (
                'Authorization: Bearer abc.def.ghi {"access_token":"secret-token",'
                '"session_id":"session-secret"}' + ("x" * 1000)
            )

        with self.assertRaises(SystemExit) as ctx:
            _http.check(cast(Response, Resp()), "label")
        message = str(ctx.exception)
        self.assertIn("label error 401", message)
        self.assertIn("Bearer <redacted>", message)
        self.assertIn("<truncated>", message)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("session-secret", message)

    def test_login_saves_lemonade_creds_before_cmt_failure(self):
        saved = []
        args = Namespace(email="u@example.com", channel="email", cmt_device_id=None)
        with mock.patch("lemonade.auth.load_creds", return_value={}), \
             mock.patch("lemonade.auth.lemonade_presign", return_value="session"), \
             mock.patch("lemonade.auth.lemonade_sign_in_otp", return_value="token"), \
             mock.patch("lemonade.auth.cmt_login_step1", side_effect=SystemExit("cmt failed")), \
             mock.patch("lemonade.auth.save_creds", side_effect=lambda creds: saved.append(dict(creds))), \
             mock.patch("builtins.input", return_value="123456"), \
             redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.cmd_login(args)
        self.assertEqual(saved[0]["lemonade_access_token"], "token")
        self.assertEqual(saved[0]["lemonade_email"], "u@example.com")
        self.assertIn("cmt_device_id", saved[0])
        self.assertNotIn("cmt_session_id", saved[0])

    def test_cmt_trips_reports_missing_cmt_session(self):
        parser = cli._build_parser()
        args = parser.parse_args(["cmt-trips", "--output-dir", "/tmp/out"])
        with mock.patch("lemonade.auth.require_creds", return_value={"cmt_device_id": "dev"}):
            with self.assertRaises(SystemExit) as ctx:
                cli.cmd_cmt_trips(args)
        self.assertIn("Missing CMT credentials: cmt_session_id", str(ctx.exception))

    def test_save_creds_preserves_unspecified_secret_keys(self):
        saved = []
        with mock.patch("lemonade.auth.load_config", return_value={"lemonade_email": "u@example.com"}), \
             mock.patch("lemonade.auth.save_config", side_effect=saved.append), \
             mock.patch("keyring.get_password", return_value='{"lemonade_access_token": "tok"}'), \
             mock.patch("keyring.set_password") as set_password:
            auth.save_creds({"cmt_session_id": "cmt", "cmt_processing_sequence": 1})

        self.assertEqual(saved[0]["lemonade_email"], "u@example.com")
        self.assertEqual(saved[0]["cmt_processing_sequence"], 1)
        stored = set_password.call_args.args[2]
        self.assertIn('"lemonade_access_token": "tok"', stored)
        self.assertIn('"cmt_session_id": "cmt"', stored)


if __name__ == "__main__":
    unittest.main()
