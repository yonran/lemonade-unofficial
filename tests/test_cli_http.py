import io
import unittest
from contextlib import redirect_stderr
from unittest import mock

from lemonade import _http, cli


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
            _http.check(Resp(), "label")
        message = str(ctx.exception)
        self.assertIn("label error 401", message)
        self.assertIn("Bearer <redacted>", message)
        self.assertIn("<truncated>", message)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("session-secret", message)


if __name__ == "__main__":
    unittest.main()
