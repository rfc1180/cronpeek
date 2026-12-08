"""Unit tests for cronpeek.audit."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from cronpeek.audit import audit_crontab, parse_window
from cronpeek.cron import CronError


class TestWindowParsing(unittest.TestCase):
    def test_valid_windows(self) -> None:
        self.assertEqual(parse_window("30m"), timedelta(minutes=30))
        self.assertEqual(parse_window("24h"), timedelta(hours=24))
        self.assertEqual(parse_window("7d"), timedelta(days=7))
        self.assertEqual(parse_window("1w"), timedelta(weeks=1))
        self.assertEqual(parse_window("1d12h30m"), timedelta(days=1, hours=12, minutes=30))

    def test_invalid_windows(self) -> None:
        for bad in ["", "0h", "-5m", "24x", "abc", "12"]:
            with self.subTest(spec=bad):
                with self.assertRaises(CronError):
                    parse_window(bad)


class TestCrontabAudit(unittest.TestCase):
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
        start = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
        report = audit_crontab(crontab, window=timedelta(hours=24), start=start)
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
        start = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        report = audit_crontab(crontab, window=timedelta(hours=24), start=start)
        self.assertFalse(report.has_errors)
        self.assertTrue(report.has_collisions)
        self.assertEqual(len(report.collisions), 1)
        collision = report.collisions[0]
        self.assertEqual(collision.timestamp, datetime(2026, 6, 2, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(len(collision.jobs), 2)

    def test_reports_invalid_lines_without_aborting(self) -> None:
        crontab = """
        0 1 * * * /usr/local/bin/good.sh
        99 1 * * * /usr/local/bin/bad-minute.sh
        @daily
        """
        start = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
        report = audit_crontab(crontab, window=timedelta(hours=24), start=start)
        self.assertEqual(len(report.valid_jobs), 1)
        self.assertEqual(len(report.invalid_jobs), 2)
        self.assertTrue(report.has_errors)

    def test_timezone_audit(self) -> None:
        ny = ZoneInfo("America/New_York")
        crontab = """
        0 9 * * * /usr/local/bin/job-a.sh
        0 9 * * * /usr/local/bin/job-b.sh
        """
        start = datetime(2026, 6, 1, 8, 0, tzinfo=ny)
        report = audit_crontab(
            crontab,
            window=timedelta(hours=4),
            start=start,
            tz=ny,
            tz_name="America/New_York",
        )
        self.assertEqual(len(report.collisions), 1)
        self.assertEqual(report.collisions[0].timestamp.tzinfo, ny)
        self.assertEqual(report.collisions[0].timestamp.hour, 9)


if __name__ == "__main__":
    unittest.main()
