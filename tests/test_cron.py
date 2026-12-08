"""Unit tests for cronpeek.cron (parsing, scheduling, explain, and crontab audit)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from cronpeek.cron import (
    CronError,
    CronExpression,
    audit_crontab,
    format_delta,
    parse_iso_datetime,
    parse_window,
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
        self.assertEqual(CronExpression.parse("5/20 * * * *").minute.sorted_values, [5, 25, 45])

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
            self.assertEqual(CronExpression.parse(macro).normalized, normalized)

    def test_weekday_seven_and_wrap_to_sunday(self) -> None:
        self.assertEqual(CronExpression.parse("0 0 * * 7").day_of_week.sorted_values, [0])
        self.assertEqual(CronExpression.parse("0 0 * * 5-7").day_of_week.sorted_values, [0, 5, 6])
        self.assertEqual(CronExpression.parse("0 0 * * FRI-SUN").day_of_week.sorted_values, [0, 5, 6])

    def test_case_insensitive_names(self) -> None:
        expr = CronExpression.parse("0 12 * jan,dec mon-fri")
        self.assertEqual(expr.month.sorted_values, [1, 12])
        self.assertEqual(expr.day_of_week.sorted_values, [1, 2, 3, 4, 5])

    def test_invalid_expressions(self) -> None:
        invalid = [
            "", "   ", "* * * *", "* * * * * *",
            "60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *", "* * * 13 *", "* * * * 8",
            "*/0 * * * *", "10-5 * * * *", "@unknown", "@reboot", "abc * * * *", "1,,2 * * * *",
        ]
        for raw in invalid:
            with self.subTest(expr=raw):
                with self.assertRaises(CronError):
                    CronExpression.parse(raw)


class TestCronScheduling(unittest.TestCase):
    def test_next_runs_basic(self) -> None:
        expr = CronExpression.parse("*/15 * * * *")
        start = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(
            expr.next_runs(count=4, start=start, tz=timezone.utc),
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
        self.assertEqual(
            expr.next_runs(count=3, start=start, tz=timezone.utc),
            [
                datetime(2028, 2, 29, 0, 0, tzinfo=timezone.utc),
                datetime(2032, 2, 29, 0, 0, tzinfo=timezone.utc),
                datetime(2036, 2, 29, 0, 0, tzinfo=timezone.utc),
            ],
        )

    def test_impossible_date_returns_empty(self) -> None:
        expr = CronExpression.parse("0 0 31 2 *")
        self.assertEqual(expr.next_runs(count=3, start=datetime(2026, 1, 1, tzinfo=timezone.utc)), [])

    def test_dom_and_dow_vixie_or_semantics(self) -> None:
        expr = CronExpression.parse("0 9 10 * FRI")
        runs = expr.next_runs(count=4, start=datetime(2026, 5, 1, tzinfo=timezone.utc))
        self.assertEqual(
            [r.date().isoformat() for r in runs],
            ["2026-05-01", "2026-05-08", "2026-05-10", "2026-05-15"],
        )

    def test_timezone_and_dst_spring_forward_gap(self) -> None:
        # America/New_York springs forward on 2026-03-08 02:00 -> 03:00; 02:30 must be skipped.
        ny = ZoneInfo("America/New_York")
        runs = CronExpression.parse("30 2 * * *").next_runs(
            count=3, start=datetime(2026, 3, 7, 0, 0, tzinfo=ny), tz=ny
        )
        self.assertEqual(
            [(r.year, r.month, r.day, r.hour, r.minute) for r in runs],
            [(2026, 3, 7, 2, 30), (2026, 3, 9, 2, 30), (2026, 3, 10, 2, 30)],
        )

    def test_matches(self) -> None:
        expr = CronExpression.parse("30 14 * * MON-FRI")
        self.assertTrue(expr.matches(datetime(2026, 6, 1, 14, 30, tzinfo=timezone.utc)))
        self.assertFalse(expr.matches(datetime(2026, 6, 6, 14, 30, tzinfo=timezone.utc)))

    def test_parse_iso_datetime_z_and_naive(self) -> None:
        ny = resolve_timezone("America/New_York")
        dt_z = parse_iso_datetime("2026-06-01T12:00:00Z", ny)
        self.assertEqual((dt_z.hour, dt_z.tzinfo), (8, ny))
        self.assertEqual(parse_iso_datetime("2026-06-01T08:00:00", ny), dt_z)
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


class TestCrontabAudit(unittest.TestCase):
    def test_valid_and_invalid_windows(self) -> None:
        self.assertEqual(parse_window("30m"), timedelta(minutes=30))
        self.assertEqual(parse_window("24h"), timedelta(hours=24))
        self.assertEqual(parse_window("7d"), timedelta(days=7))
        self.assertEqual(parse_window("1w"), timedelta(weeks=1))
        self.assertEqual(parse_window("1d12h30m"), timedelta(days=1, hours=12, minutes=30))
        for bad in ("", "0h", "-5m", "24x", "abc", "12"):
            with self.subTest(spec=bad):
                with self.assertRaises(CronError):
                    parse_window(bad)

    def test_ignores_comments_blanks_and_env_vars(self) -> None:
        crontab = """
        # System crontab
        SHELL=/bin/bash
        PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
        MAILTO=""

        @reboot /usr/local/bin/boot-hook.sh
        5 1 * * * /usr/local/bin/backup.sh
        35 2 * * * /usr/local/bin/cleanup.sh
        """
        report = audit_crontab(crontab, window=timedelta(hours=24), start=datetime(2026, 6, 1, tzinfo=timezone.utc))
        self.assertEqual(len(report.jobs), 3)
        self.assertFalse(report.has_errors)
        self.assertFalse(report.has_collisions)
        self.assertTrue(report.jobs[0].is_reboot)
        self.assertIsNone(report.jobs[0].next_run)

    def test_detects_overlapping_jobs(self) -> None:
        crontab = """
        @daily /usr/local/bin/db-dump.sh
        0 0 * * * /usr/local/bin/rotate-logs.sh
        15 3 * * * /usr/local/bin/sync-metrics.sh
        """
        report = audit_crontab(
            crontab, window=timedelta(hours=24), start=datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        )
        self.assertFalse(report.has_errors)
        self.assertEqual(len(report.collisions), 1)
        self.assertEqual(report.collisions[0].timestamp, datetime(2026, 6, 2, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(len(report.collisions[0].jobs), 2)

    def test_reports_invalid_lines_without_aborting(self) -> None:
        crontab = """
        0 1 * * * /usr/local/bin/good.sh
        99 1 * * * /usr/local/bin/bad-minute.sh
        @daily
        """
        report = audit_crontab(crontab, window=timedelta(hours=24), start=datetime(2026, 6, 1, tzinfo=timezone.utc))
        self.assertEqual((len(report.valid_jobs), len(report.invalid_jobs)), (1, 2))
        self.assertTrue(report.has_errors)

    def test_timezone_audit(self) -> None:
        ny = ZoneInfo("America/New_York")
        crontab = "0 9 * * * /usr/local/bin/job-a.sh\n0 9 * * * /usr/local/bin/job-b.sh\n"
        report = audit_crontab(
            crontab, window=timedelta(hours=4), start=datetime(2026, 6, 1, 8, 0, tzinfo=ny),
            tz=ny, tz_name="America/New_York",
        )
        self.assertEqual(len(report.collisions), 1)
        self.assertEqual((report.collisions[0].timestamp.tzinfo, report.collisions[0].timestamp.hour), (ny, 9))


if __name__ == "__main__":
    unittest.main()
