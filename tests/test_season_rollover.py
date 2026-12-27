import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from botocore.exceptions import ClientError


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from f1watch.api import scrape_publish_handler as scraper  # noqa: E402
from f1watch.api.lambda_handler import _load_season  # noqa: E402

IN_SEASON = datetime(2027, 6, 1, tzinfo=timezone.utc)
OFF_SEASON = datetime(2027, 12, 20, tzinfo=timezone.utc)
NEW_YEAR = datetime(2028, 1, 2, tzinfo=timezone.utc)


def _schedule(year):
    return [{"event": "Abu Dhabi", "session": "Grand Prix", "start": f"{year}-12-12T13:00:00-00:00"}]


def _http_error(status):
    return requests.exceptions.HTTPError(response=Mock(status_code=status))


class TestApiSeason(unittest.TestCase):
    def _year(self, available, now, env=None):
        def load(key):
            year = int(key.split("_")[0])
            if year not in available:
                raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
            return _schedule(year), now

        with patch.dict(os.environ, env or {}):
            if not env:
                os.environ.pop("F1_YEAR", None)
            return _load_season(load, now)[0]

    def test_season_selection(self):
        cases = [
            ("in season", {2027, 2028}, IN_SEASON, 2027),
            ("off season, next calendar unpublished", {2027}, OFF_SEASON, 2027),
            ("off season, next calendar published", {2027, 2028}, OFF_SEASON, 2028),
            ("new year, new calendar published", {2027, 2028}, NEW_YEAR, 2028),
            ("new year, new calendar missing", {2027}, NEW_YEAR, 2027),
        ]
        for name, available, now, expected in cases:
            with self.subTest(name):
                self.assertEqual(self._year(available, now), expected)

    def test_f1_year_pins_season(self):
        self.assertEqual(self._year({2027, 2028}, OFF_SEASON, {"F1_YEAR": "2027"}), 2027)

    def test_no_data_and_access_errors_are_raised(self):
        with self.assertRaisesRegex(RuntimeError, "No schedule data"):
            self._year(set(), IN_SEASON)

        denied = Mock(side_effect=ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject"))
        with self.assertRaises(ClientError):
            _load_season(denied, IN_SEASON)


class TestScraperRollover(unittest.TestCase):
    def _run(self, now, schedules, drivers=("driver",), env=None):
        def get_schedule(year):
            result = schedules[year]
            if isinstance(result, Exception):
                raise result
            return result

        self.s3 = Mock()
        with (
            patch.dict(os.environ, {"DATA_BUCKET": "bucket", "F1_YEAR": "", **(env or {})}),
            patch.object(scraper.boto3, "client", return_value=self.s3),
            patch.object(scraper, "get_f1_schedule", side_effect=get_schedule),
            patch.object(scraper, "get_drivers", return_value=list(drivers)),
            patch.object(scraper, "get_teams", return_value=["team"]),
            redirect_stdout(io.StringIO()),
        ):
            return sorted(scraper.run_scrape_publish(now)["counts"])

    def test_in_season_only_scrapes_current_year(self):
        self.assertEqual(self._run(IN_SEASON, {2027: _schedule(2027)}), ["2027"])

    def test_off_season_publishes_next_year(self):
        years = self._run(OFF_SEASON, {2027: _schedule(2027), 2028: _schedule(2028)})
        self.assertEqual(years, ["2027", "2028"])
        keys = {call.kwargs["Key"] for call in self.s3.put_object.call_args_list}
        self.assertIn("2028_schedule.json", keys)

    def test_unpublished_calendar_is_not_a_failure(self):
        for missing in (_http_error(404), []):
            with self.subTest(missing=missing):
                years = self._run(OFF_SEASON, {2027: _schedule(2027), 2028: missing})
                self.assertEqual(years, ["2027"])

    def test_broken_next_calendar_is_a_failure(self):
        for error in (_http_error(503), RuntimeError("Schedule scrape incomplete")):
            with self.subTest(error=error), self.assertRaises(type(error)):
                self._run(OFF_SEASON, {2027: _schedule(2027), 2028: error})

    def test_pinned_year_does_not_roll_over(self):
        years = self._run(OFF_SEASON, {2027: _schedule(2027)}, env={"F1_YEAR": "2027"})
        self.assertEqual(years, ["2027"])

    def test_empty_scrape_fails_without_writing(self):
        with self.assertRaisesRegex(RuntimeError, "drivers"):
            self._run(IN_SEASON, {2027: _schedule(2027)}, drivers=())
        self.s3.put_object.assert_not_called()

    def test_handler_raises_on_failure_and_logs_success(self):
        with patch.object(scraper, "run_scrape_publish", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                scraper.lambda_handler({}, None)

        output = io.StringIO()
        with (
            patch.object(scraper, "run_scrape_publish", return_value={"ok": 1}),
            redirect_stdout(output),
        ):
            scraper.lambda_handler({}, None)
        self.assertIn(scraper.SUCCESS_MARKER, output.getvalue())
        alerts = (REPO_ROOT / "infra" / "alerts.tf").read_text(encoding="utf-8")
        self.assertIn(f'"{scraper.SUCCESS_MARKER}"', alerts)


if __name__ == "__main__":
    unittest.main()
