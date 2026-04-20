import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from lemonade_unofficial import api


class ApiTests(unittest.TestCase):
    def test_service_base_url_resolves_known_services(self):
        self.assertEqual(api._service_base_url(None), api.LEMONADE_MOBILE_BASE)
        self.assertEqual(api._service_base_url({"name": "mobile-api"}), api.LEMONADE_MOBILE_BASE)
        self.assertEqual(api._service_base_url({"name": "monolith"}), api.LEMONADE_MONOLITH_BASE)
        with self.assertRaises(SystemExit):
            api._service_base_url({"name": "unknown"})

    def test_lemonade_headers_use_android_version_code(self):
        with mock.patch.dict(api.os.environ, {"TZ": "America/Los_Angeles"}, clear=False):
            headers = api._lemonade_headers("tok")
        self.assertEqual(headers["platform"], "android")
        self.assertEqual(headers["client-version"], "90300000")
        self.assertEqual(headers["timezone"], "America/Los_Angeles")
        self.assertEqual(headers["Authentication"], "tok")
        self.assertEqual(headers["Authorization"], "Bearer tok")

    def test_scan_actions_for_trips_finds_arbitrary_nested_metadata(self):
        payload = {
            "someFutureContainer": {
                "items": [
                    {"type": "noop"},
                    {"type": "trips", "metadata": {"requestInfo": {"request": {"path": "x"}}}},
                ]
            }
        }
        self.assertEqual(
            api._scan_actions_for_trips(payload),
            {"requestInfo": {"request": {"path": "x"}}},
        )

    def test_scan_actions_for_trips_finds_dialog_data(self):
        payload = {
            "type": "SHOW_DIALOG",
            "metadata": {
                "dialog": {
                    "actions": [
                        {"type": "TRIPS", "data": {"requestInfo": {"request": {"path": "y"}}}}
                    ]
                }
            },
        }
        self.assertEqual(
            api._scan_actions_for_trips(payload),
            {"requestInfo": {"request": {"path": "y"}}},
        )

    def test_scan_actions_for_trips_descends_presentation_item(self):
        payload = {
            "actionsData": {
                "actions": [
                    {
                        "type": "trips",
                        "title": "Trips",
                        "action": {
                            "type": "trips",
                            "data": {"requestInfo": {"request": {"path": "z"}}},
                        },
                    }
                ]
            }
        }
        self.assertEqual(
            api._scan_actions_for_trips(payload),
            {"requestInfo": {"request": {"path": "z"}}},
        )

    def test_iter_month_range_is_chronological_and_inclusive(self):
        self.assertEqual(
            list(api.iter_month_range(2025, 11, 2026, 2)),
            [(2025, 11), (2025, 12), (2026, 1), (2026, 2)],
        )

    def test_sync_trips_all_stops_after_empty_months(self):
        class FakeDateTime:
            @classmethod
            def now(cls):
                return cls()

            year = 2026
            month = 4

        fetched = []

        def fake_fetch(_metadata, year, month, _creds):
            fetched.append((year, month))
            trips = [{}] if (year, month) == (2026, 3) else []
            return {"sections": [{"trips": trips}]}

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(api, "datetime", FakeDateTime), \
                 mock.patch.object(api, "discover_trips_request", return_value={}), \
                 mock.patch.object(api, "fetch_trips_for_month", side_effect=fake_fetch), \
                 redirect_stdout(StringIO()):
                api.sync_trips({}, Path(tmp), stop_after_empty=2)

            self.assertEqual(fetched, [(2026, 4), (2026, 3), (2026, 2), (2026, 1)])
            self.assertTrue((Path(tmp) / "trips" / "2026-04.json").exists())
            self.assertEqual(
                json.loads((Path(tmp) / "trips" / "2026-03.json").read_text()),
                {"sections": [{"trips": [{}]}]},
            )

    def test_sync_trips_bounded_months_do_not_empty_stop(self):
        fetched = []

        def fake_fetch(_metadata, year, month, _creds):
            fetched.append((year, month))
            return {"sections": []}

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(api, "discover_trips_request", return_value={}), \
                 mock.patch.object(api, "fetch_trips_for_month", side_effect=fake_fetch), \
                 redirect_stdout(StringIO()):
                api.sync_trips(
                    {},
                    Path(tmp),
                    months=list(api.iter_month_range(2026, 1, 2026, 3)),
                    stop_after_empty=None,
                )

        self.assertEqual(fetched, [(2026, 1), (2026, 2), (2026, 3)])

    def test_fetch_trips_requires_request_info_path_before_http(self):
        with mock.patch.object(api, "_mobile_request") as mobile_request:
            with self.assertRaises(SystemExit) as ctx:
                api.fetch_trips_for_month({"requestInfo": {"request": {}}}, 2026, 4, {})
        self.assertIn("missing path", str(ctx.exception))
        mobile_request.assert_not_called()

    def test_fetch_trips_for_month_uses_full_utc_month_bounds(self):
        metadata = {
            "requestInfo": {
                "request": {
                    "method": "GET",
                    "path": "/trips/policy",
                    "params": {"policyId": "policy"},
                },
                "initialFilteringParams": {"startDate": "old", "endDate": "old"},
            }
        }
        with mock.patch.object(api, "_mobile_request", return_value={"sections": []}) as mobile_request:
            api.fetch_trips_for_month(metadata, 2026, 4, {})

        args = mobile_request.call_args.args
        self.assertEqual(args[0], "GET")
        self.assertEqual(args[1], "/trips/policy")
        self.assertEqual(
            args[2],
            {
                "policyId": "policy",
                "startDate": "2026-04-01T00:00:00Z",
                "endDate": "2026-04-30T23:59:59Z",
            },
        )

    def test_fetch_trip_route_appends_trip_id_and_preserves_params(self):
        request = {
            "method": "GET",
            "path": "/trips/trip_route/",
            "params": {"policyPublicId": "LCP"},
            "serviceParams": {"name": "mobile-api"},
        }
        with mock.patch.object(api, "_mobile_request", return_value={"route": []}) as mobile_request:
            api.fetch_trip_route(request, "trip-1", {})

        mobile_request.assert_called_once_with(
            "GET",
            "/trips/trip_route/trip-1",
            {"policyPublicId": "LCP"},
            None,
            {},
            {"name": "mobile-api"},
        )

    def test_fetch_and_write_trip_routes_uses_month_trip_route_request(self):
        data = {
            "tripRouteRequest": {
                "method": "GET",
                "path": "/trips/trip_route/",
                "params": {"policyPublicId": "LCP"},
            },
            "sections": [
                {
                    "trips": [
                        {"id": "trip-a"},
                        {"id": "trip-b"},
                        {"id": "trip-a"},
                    ]
                }
            ],
        }

        def fake_route(_request, trip_id, _creds):
            return {"id": trip_id, "route": []}

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(api, "fetch_trip_route", side_effect=fake_route), \
                 redirect_stdout(StringIO()):
                written, failed, skipped = api.fetch_and_write_trip_routes(
                    data,
                    Path(tmp),
                    {},
                )

            self.assertEqual((written, failed, skipped), (2, 0, 0))
            self.assertEqual(
                json.loads((Path(tmp) / "trip-a.json").read_text()),
                {"id": "trip-a", "route": []},
            )
            self.assertTrue((Path(tmp) / "trip-b.json").exists())

    def test_fetch_and_write_trip_routes_skips_existing_route_file_by_default(self):
        data = {
            "tripRouteRequest": {
                "method": "GET",
                "path": "/trips/trip_route/",
                "params": {"policyPublicId": "LCP"},
            },
            "sections": [{"trips": [{"id": "trip-a"}]}],
        }

        with tempfile.TemporaryDirectory() as tmp:
            route_path = Path(tmp) / "trip-a.json"
            route_path.write_text(json.dumps({"route": []}, indent=2, sort_keys=True) + "\n")
            before = route_path.stat().st_mtime_ns
            with mock.patch.object(api, "fetch_trip_route", return_value={"route": []}) as fetch_route, \
                 redirect_stdout(StringIO()):
                written, failed, skipped = api.fetch_and_write_trip_routes(
                    data,
                    Path(tmp),
                    {},
                )

            self.assertEqual((written, failed, skipped), (0, 0, 1))
            fetch_route.assert_not_called()
            self.assertEqual(route_path.stat().st_mtime_ns, before)

    def test_fetch_and_write_trip_routes_refreshes_existing_route_file_when_requested(self):
        data = {
            "tripRouteRequest": {
                "method": "GET",
                "path": "/trips/trip_route/",
                "params": {"policyPublicId": "LCP"},
            },
            "sections": [{"trips": [{"id": "trip-a"}]}],
        }

        with tempfile.TemporaryDirectory() as tmp:
            route_path = Path(tmp) / "trip-a.json"
            route_path.write_text(json.dumps({"route": []}, indent=2, sort_keys=True) + "\n")
            with mock.patch.object(api, "fetch_trip_route", return_value={"route": [{"location": {"lat": 1, "lng": 2}}]}) as fetch_route, \
                 redirect_stdout(StringIO()):
                written, failed, skipped = api.fetch_and_write_trip_routes(
                    data,
                    Path(tmp),
                    {},
                    refresh_existing=True,
                )

            self.assertEqual((written, failed, skipped), (1, 0, 0))
            fetch_route.assert_called_once()
            self.assertEqual(
                json.loads(route_path.read_text()),
                {"route": [{"location": {"lat": 1, "lng": 2}}]},
            )

    def test_fetch_and_write_trip_routes_skips_when_route_request_absent(self):
        data = {"sections": [{"trips": [{"id": "trip-a"}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(api, "fetch_trip_route") as fetch_route, \
                 redirect_stdout(StringIO()):
                result = api.fetch_and_write_trip_routes(data, Path(tmp), {})
        self.assertEqual(result, (0, 0, 1))
        fetch_route.assert_not_called()
        self.assertFalse((Path(tmp) / "trip-a.json").exists())


if __name__ == "__main__":
    unittest.main()
