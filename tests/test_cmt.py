import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from lemonade import cmt


class CmtTests(unittest.TestCase):
    def test_prefix_candidates_prefer_user_secret_then_short_user_then_account(self):
        creds = {
            "cmt_user_secret": "secret/",
            "cmt_short_user_id": 123,
            "cmt_account_id": "acct",
        }
        self.assertEqual(
            cmt._cmt_s3_prefix_candidates(creds),
            ["secret/", "123/", "acct/"],
        )

    def test_download_available_s3_details_uses_listed_keys_only(self):
        calls = []

        def fake_download(drive_id, prefix, _aws, dest, listed):
            calls.append((drive_id, prefix, dest.name, sorted(listed)))
            return True

        with tempfile.TemporaryDirectory() as tmp:
            trips_dir = Path(tmp)
            (trips_dir / "drive-a.json").write_text(json.dumps({"drive_id": "drive-a"}))
            with mock.patch.object(cmt, "get_aws_tokens", return_value={"access_key": "a"}), \
                 mock.patch.object(cmt, "_s3_list_prefix", return_value=["123/drive-a.gz"]), \
                 mock.patch.object(cmt, "download_drive_detail", side_effect=fake_download):
                count = cmt._download_available_s3_details(
                    {"cmt_short_user_id": 123},
                    trips_dir,
                )

        self.assertEqual(count, 1)
        self.assertEqual(calls, [("drive-a", "123/", "drive-a.gz", ["123/drive-a.gz"])])

    def test_local_drive_ids_ignores_visible_trip_month_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            trips_dir = Path(tmp)
            (trips_dir / "2026-04.json").write_text(json.dumps({"sections": []}))
            (trips_dir / "drive-a.json").write_text(json.dumps({"drive_id": "drive-a"}))
            self.assertEqual(cmt._local_drive_ids(trips_dir), ["drive-a"])

    def test_sync_retries_s3_for_existing_drive_json_when_incremental_list_empty(self):
        calls = []

        def fake_download_details(_creds, trips_dir):
            calls.append(sorted(p.name for p in trips_dir.glob("*.json")))
            return 1

        with tempfile.TemporaryDirectory() as tmp:
            trips_dir = Path(tmp) / "trips"
            trips_dir.mkdir()
            (trips_dir / "old-drive.json").write_text(json.dumps({"drive_id": "old-drive"}))
            with mock.patch.object(cmt, "refresh_cmt_session", side_effect=SystemExit("nope")), \
                 mock.patch.object(cmt, "get_drive_list", return_value={"processing_sequence": 10, "drives": []}), \
                 mock.patch.object(cmt, "save_creds"), \
                 mock.patch.object(cmt, "_download_available_s3_details", side_effect=fake_download_details), \
                 redirect_stdout(StringIO()):
                cmt.sync_cmt_trips({"cmt_processing_sequence": 0}, Path(tmp))

        self.assertEqual(calls, [["old-drive.json"]])


if __name__ == "__main__":
    unittest.main()
