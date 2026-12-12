"""Tests for the canonical policy-timezone logical-day calculation."""

import unittest
from datetime import date, datetime, timezone

import logical_day


class LogicalDayTests(unittest.TestCase):
    def test_utc_midnight_is_attributed_to_policy_timezone(self):
        value = "2026-11-29T18:30:00+00:00"
        self.assertEqual(
            logical_day.logical_day(value, "Asia/Dhaka"),
            "2026-11-30",
        )

    def test_datetime_is_converted_before_date_extraction(self):
        value = datetime(2026, 11, 29, 18, 30, tzinfo=timezone.utc)
        self.assertEqual(
            logical_day.logical_day(value, "Asia/Dhaka"),
            "2026-11-30",
        )

    def test_date_is_preserved_as_an_already_logical_date(self):
        self.assertEqual(
            logical_day.logical_day(date(2026, 11, 29), "Asia/Dhaka"),
            "2026-11-29",
        )

    def test_utc_z_suffix_is_supported(self):
        self.assertEqual(
            logical_day.logical_day("2026-11-29T00:00:00Z", "UTC"),
            "2026-11-29",
        )

    def test_invalid_timestamp_fails_closed(self):
        for value in ("", "not-a-time", True, object()):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError):
                    logical_day.logical_day(value, "UTC")

    def test_unknown_timezone_fails_closed(self):
        with self.assertRaises(ValueError):
            logical_day.logical_day("2026-11-29T00:00:00Z", "Not/AZone")

    def test_record_logical_day_uses_attempt_timestamp(self):
        record = {"attempt_at": "2026-11-29T18:30:00+00:00"}
        self.assertEqual(
            logical_day.record_logical_day(record, "Asia/Dhaka"),
            "2026-11-30",
        )

    def test_record_without_timestamp_returns_none(self):
        self.assertIsNone(logical_day.record_logical_day({}, "Asia/Dhaka"))


if __name__ == "__main__":
    unittest.main()
