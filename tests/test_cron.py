"""Unit tests for cronpeek.cron."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from cronpeek.cron import (
    CronError,
    CronExpression,
    format_delta,
    parse_iso_datetime,
    resolve_timezone,
)


class TestCronParsing(unittest.TestCase):
    def test_standard_fields_and_wildcards(self) -> None:
        expr = CronExpression.parse("* * * * *")
        self.assertEqual(len(expr.minute.values), 60)
        self.assertEqual(len(expr.hour.values), 24)
        self.assertEqual(len(expr.day_of_month.values), 31)
        self.assertEqual(len(expr.month.values), 12)
        self.assertEqual(len(expr.day_of_week.values), 7)

    def test_steps_ranges_and_lists(self) -> None:
        expr = CronExpression.parse("*/15 1-10/2 1,15 JAN-MAR MON,WED,FRI")
        self.assertEqual(expr.minute.sorted_values, [0, 15, 30, 45])
        self.assertEqual(expr.hour.sorted_values, [1, 3, 5, 7, 9])
        self.assertEqual(expr.day_of_month.sorted_values, [1, 15])
        self.assertEqual(expr.month.sorted_values, [1, 2, 3])
        self.assertEqual(expr.day_of_week.sorted_values, [1, 3, 5])

    def test_step_with_start_value(self) -> None:
        expr = CronExpression.parse("5/20 * * * *")
        self.assertEqual(expr.minute.sorted_values, [5, 25, 45])

    def test_macros(self) -> None:
        expected = {
            "@hourly": "0 * * * *",
            "@daily": "0 0 * * *",
            "@midnight": "0 0 * * *",
            "@weekly": "0 0 * * 0",
            "@monthly": "0 0 1 * *",
            "@yearly": "0 0 1 1 *",
            "@annually": "0 0 1 1 *",
        }
        for macro, normalized in expected.items():
            expr = CronExpression.parse(macro)
            self.assertEqual(expr.normalized, normalized)

    def test_weekday_seven_and_wrap_to_sunday(self) -> None:
        self.assertEqual(CronExpression.parse("0 0 * * 7").day_of_week.sorted_values, [0])
        self.assertEqual(
            CronExpression.parse("0 0 * * 5-7").day_of_week.sorted_values, [0, 5, 6]
        )
        self.assertEqual(
            CronExpression.parse("0 0 * * FRI-SUN").day_of_week.sorted_values, [0, 5, 6]
        )

    def test_case_insensitive_names(self) -> None:
        expr = CronExpression.parse("0 12 * jan,dec mon-fri")
        self.assertEqual(expr.month.sorted_values, [1, 12])
        self.assertEqual(expr.day_of_week.sorted_values, [1, 2, 3, 4, 5])

    def test_invalid_expressions(self) -> None:
        invalid = [
            "",
            "   ",
            "* * * *",
            "* * * * * *",
            "60 * * * *",
            "* 24 * * *",
            "* * 0 * *",
            "* * 32 * *",
            "* * * 13 *",
            "* * * * 8",
            "*/0 * * * *",
            "10-5 * * * *",
            "@unknown",
            "@reboot",
            "abc * * * *",
            "1,,2 * * * *",
        ]
        for raw in invalid:
            with self.subTest(expr=raw):
                with self.assertRaises(CronError):
                    CronExpression.parse(raw)


class TestCronScheduling(unittest.TestCase):
    def test_next_runs_basic(self) -> None:
        expr = CronExpression.parse("*/15 * * * *")
        start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
        runs = expr.next_runs(count=4, start=start, tz=timezone.utc)
        self.assertEqual(
            runs,
            [
                datetime(2026, 6, 1, 10, 15, tzinfo=timezone.utc),
                datetime(2026, 6, 1, 10, 30, tzinfo=timezone.utc),
                datetime(2026, 6, 1, 10, 45, tzinfo=timezone.utc),
                datetime(2026, 6, 1, 11, 0, tzinfo=timezone.utc),
            ],
        )

    def test_february_29_leap_years(self) -> None:
        expr = CronExpression.parse("0 0 29 2 *")
        start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        runs = expr.next_runs(count=3, start=start, tz=timezone.utc)
        self.assertEqual(
            runs,
            [
                datetime(2028, 2, 29, 0, 0, tzinfo=timezone.utc),
                datetime(2032, 2, 29, 0, 0, tzinfo=timezone.utc),
                datetime(2036, 2, 29, 0, 0, tzinfo=timezone.utc),
            ],
        )

    def test_impossible_date_returns_empty(self) -> None:
        expr = CronExpression.parse("0 0 31 2 *")
        start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(expr.next_runs(count=3, start=start, tz=timezone.utc), [])

    def test_dom_and_dow_vixie_or_semantics(self) -> None:
        # 2026-05-01 is Friday; 2026-05-08 is Friday; 2026-05-15 is Friday;
        # 2026-05-10 is Sunday (DOM=10 matches even though DOW=FRI does not).
        expr = CronExpression.parse("0 9 10 * FRI")
        start = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
        runs = expr.next_runs(count=4, start=start, tz=timezone.utc)
        self.assertEqual(
            [r.date().isoformat() for r in runs],
            ["2026-05-01", "2026-05-08", "2026-05-10", "2026-05-15"],
        )

    def test_timezone_and_dst_spring_forward_gap(self) -> None:
        # In America/New_York, DST springs forward on 2026-03-08 at 02:00 -> 03:00.
        # 02:30 local time does not exist on 2026-03-08 and must be skipped.
        ny = ZoneInfo("America/New_York")
        expr = CronExpression.parse("30 2 * * *")
        start = datetime(2026, 3, 7, 0, 0, tzinfo=ny)
        runs = expr.next_runs(count=3, start=start, tz=ny)
        self.assertEqual(
            [(r.year, r.month, r.day, r.hour, r.minute) for r in runs],
            [
                (2026, 3, 7, 2, 30),
                (2026, 3, 9, 2, 30),
                (2026, 3, 10, 2, 30),
            ],
        )

    def test_matches(self) -> None:
        expr = CronExpression.parse("30 14 * * MON-FRI")
        self.assertTrue(expr.matches(datetime(2026, 6, 1, 14, 30, tzinfo=timezone.utc)))
        self.assertFalse(expr.matches(datetime(2026, 6, 6, 14, 30, tzinfo=timezone.utc)))

    def test_parse_iso_datetime_z_and_naive(self) -> None:
        ny = resolve_timezone("America/New_York")
        dt_z = parse_iso_datetime("2026-06-01T12:00:00Z", ny)
        self.assertEqual(dt_z.hour, 8)
        self.assertEqual(dt_z.tzinfo, ny)

        dt_naive = parse_iso_datetime("2026-06-01T08:00:00", ny)
        self.assertEqual(dt_naive, dt_z)

        with self.assertRaises(CronError):
            parse_iso_datetime("not-a-date", ny)

    def test_format_delta(self) -> None:
        self.assertEqual(format_delta(timedelta(seconds=0)), "now")
        self.assertEqual(format_delta(timedelta(minutes=14)), "in 14m")
        self.assertEqual(format_delta(timedelta(hours=2, minutes=15)), "in 2h 15m")
        self.assertEqual(format_delta(timedelta(days=3, hours=4)), "in 3d 4h")


class TestCronExplain(unittest.TestCase):
    def test_human_explanations(self) -> None:
        cases = [
            ("* * * * *", "Every minute"),
            ("*/5 * * * *", "Every 5 minutes"),
            ("@hourly", "Every hour, on the hour"),
            ("15 * * * *", "At minute 15 past every hour"),
            ("0 9 * * 1-5", "At 09:00, Monday through Friday"),
            ("30 14 * * MON,WED,FRI", "At 14:30, on Monday, Wednesday, and Friday"),
            ("0 0 1 * *", "At 00:00, on day 1 of the month"),
            ("0 0 29 2 *", "At 00:00, on day 29 of the month, in February"),
            ("0 9 15 * FRI", "At 09:00, on day 15 of the month or on Friday"),
            ("*/15 9-17 * * 1-5", "Every 15 minutes, between 09:00 and 17:59, Monday through Friday"),
        ]
        for raw, expected in cases:
            with self.subTest(expr=raw):
                self.assertEqual(CronExpression.parse(raw).explain(), expected)


if __name__ == "__main__":
    unittest.main()
