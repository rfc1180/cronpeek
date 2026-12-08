"""End-to-end CLI tests for cronpeek."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cronpeek.cli import (
    EXIT_COLLISIONS,
    EXIT_ERROR,
    EXIT_OK,
    _md_code,
    _md_escape,
    _use_color,
    main,
)


class _TtyStringIO(io.StringIO):
    def isatty(self) -> bool:
        return True


class TestCLI(unittest.TestCase):
    def _run(self, argv: list[str], stdin_text: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if stdin_text is not None:
                with mock.patch("sys.stdin", io.StringIO(stdin_text)):
                    code = main(argv)
            else:
                code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_explain_text_and_json(self) -> None:
        code, out, err = self._run([
            "explain", "*/15 9-17 * * MON-FRI",
            "--next", "3", "--tz", "UTC", "--from", "2026-06-01T08:50:00Z",
        ])
        self.assertEqual((code, err), (EXIT_OK, ""))
        self.assertIn("Every 15 minutes, between 09:00 and 17:59, Monday through Friday", out)
        self.assertIn("2026-06-01 09:00 UTC", out)

        code_j, out_j, _ = self._run([
            "explain", "@daily", "--next", "2", "--from", "2026-06-01T10:00:00Z", "--json",
        ])
        self.assertEqual(code_j, EXIT_OK)
        data = json.loads(out_j)
        self.assertEqual(data["normalized"], "0 0 * * *")
        self.assertEqual(len(data["next_runs"]), 2)
        self.assertEqual(data["next_runs"][0]["timestamp"], "2026-06-02T00:00:00+00:00")

    def test_direct_shorthand_explain(self) -> None:
        code, out, err = self._run([
            "*/15 9-17 * * MON-FRI", "--next", "2", "--from", "2026-06-01T08:50:00Z",
        ])
        self.assertEqual((code, err), (EXIT_OK, ""))
        self.assertIn("Every 15 minutes, between 09:00 and 17:59, Monday through Friday", out)
        self.assertIn("2026-06-01 09:00 UTC", out)

        # Flags before expression also work seamlessly.
        code_f, out_f, err_f = self._run([
            "--next", "2", "--json", "--from", "2026-06-01T10:00:00Z", "@daily",
        ])
        self.assertEqual((code_f, err_f), (EXIT_OK, ""))
        self.assertEqual(json.loads(out_f)["normalized"], "0 0 * * *")

    def test_explain_invalid_expression_exit_code(self) -> None:
        for argv in (["explain", "99 * * * *"], ["99 * * * *"]):
            code, _, err = self._run(argv)
            self.assertEqual(code, EXIT_ERROR)
            self.assertIn("error:", err)

    def test_audit_clean_crontab_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "crontab"
            path.write_text(
                "# Clean schedule\n0 1 * * * /usr/local/bin/backup.sh\n30 2 * * * /usr/local/bin/vacuum.sh\n",
                encoding="utf-8",
            )
            code, out, err = self._run([
                "audit", str(path), "--window", "24h", "--from", "2026-06-01T00:00:00Z",
            ])
            self.assertEqual((code, err), (EXIT_OK, ""))
            self.assertIn("No schedule collisions detected", out)

    def test_audit_collisions_exit_code_and_json(self) -> None:
        crontab = "@hourly /usr/local/bin/sync.sh\n0 * * * * /usr/local/bin/report.sh\n"
        code, out, err = self._run(
            ["audit", "-", "--window", "2h", "--from", "2026-06-01T00:15:00Z", "--json"],
            stdin_text=crontab,
        )
        self.assertEqual((code, err), (EXIT_COLLISIONS, ""))
        data = json.loads(out)
        self.assertEqual(data["summary"]["collisions"], 2)
        self.assertEqual(len(data["collisions"]), 2)

    def test_audit_missing_file_and_invalid_entry(self) -> None:
        code, _, err = self._run(["audit", "/nonexistent/path/crontab"])
        self.assertEqual(code, EXIT_ERROR)
        self.assertIn("not found", err)

        code_bad, out_bad, _ = self._run(
            ["audit", "-", "--from", "2026-06-01T00:00:00Z"],
            stdin_text="bad * * * * /bin/true\n",
        )
        self.assertEqual(code_bad, EXIT_ERROR)
        self.assertIn("[ERR]", out_bad)

    def test_explain_markdown_format(self) -> None:
        code, out, err = self._run([
            "explain", "*/15 9-17 * * MON-FRI",
            "--next", "2", "--from", "2026-06-01T08:50:00Z", "--format", "md",
        ])
        self.assertEqual((code, err), (EXIT_OK, ""))
        self.assertIn("**Expression:** `*/15 9-17 * * MON-FRI`", out)
        self.assertIn("**Timezone:** `UTC`", out)
        self.assertIn("| # | Next Run | Relative |", out)
        self.assertIn("| 1 | 2026-06-01 09:00 UTC | in 10m |", out)
        self.assertIn("| 2 | 2026-06-01 09:15 UTC | in 25m |", out)

        # Macro includes Normalized line.
        code_m, out_m, err_m = self._run([
            "@daily", "--next", "1", "--from", "2026-06-01T10:00:00Z", "--format", "md",
        ])
        self.assertEqual((code_m, err_m), (EXIT_OK, ""))
        self.assertIn("**Expression:** `@daily`", out_m)
        self.assertIn("**Normalized:** `0 0 * * *`", out_m)

        # Impossible date renders clear italic note instead of an empty table.
        code_imp, out_imp, err_imp = self._run([
            "0 0 31 2 *", "--next", "2", "--from", "2026-06-01T00:00:00Z", "--format", "md",
        ])
        self.assertEqual((code_imp, err_imp), (EXIT_OK, ""))
        self.assertIn("_No upcoming runs found", out_imp)
        self.assertNotIn("| # |", out_imp)

    def test_audit_markdown_format(self) -> None:
        crontab = (
            "@reboot /usr/local/bin/warm-cache.sh\n"
            "@daily /usr/local/bin/backup.sh | tee /var/log/backup.log\n"
            "0 0 * * * /usr/local/bin/rotate.sh\n"
        )
        code, out, err = self._run(
            ["audit", "-", "--window", "24h", "--from", "2026-06-01T00:15:00Z", "--format", "md"],
            stdin_text=crontab,
        )
        self.assertEqual((code, err), (EXIT_COLLISIONS, ""))
        self.assertIn("### Crontab Audit: `<stdin>`", out)
        self.assertIn("| Line | Status | Schedule | Explanation | Next Run | Command |", out)
        self.assertIn("| 1 | OK | `@reboot` | At system startup | on reboot |", out)
        # Pipe inside command must be escaped so Markdown table columns stay intact.
        self.assertIn("`/usr/local/bin/backup.sh \\| tee /var/log/backup.log`", out)
        self.assertIn("#### Collisions within `24h`", out)
        self.assertIn("| 2026-06-02 00:00 UTC |", out)

        # Clean crontab with invalid entry renders ERR row.
        code_err, out_err, _ = self._run(
            ["audit", "-", "--from", "2026-06-01T00:00:00Z", "--format", "md"],
            stdin_text="99 * * * * /bin/true\n",
        )
        self.assertEqual(code_err, EXIT_ERROR)
        self.assertIn("| 1 | ERR |", out_err)

    def test_format_json_alias_and_conflict(self) -> None:
        code, out, err = self._run([
            "explain", "@daily", "--next", "1", "--from", "2026-06-01T10:00:00Z", "--format", "json",
        ])
        self.assertEqual((code, err), (EXIT_OK, ""))
        self.assertEqual(json.loads(out)["normalized"], "0 0 * * *")

        # --json combined with --format json is fine; with --format md is an error.
        code_ok, _, err_ok = self._run([
            "explain", "@daily", "--next", "1", "--json", "--format", "json",
        ])
        self.assertEqual((code_ok, err_ok), (EXIT_OK, ""))

        code_bad, _, err_bad = self._run([
            "explain", "@daily", "--json", "--format", "md",
        ])
        self.assertEqual(code_bad, EXIT_ERROR)
        self.assertIn("Cannot combine --json with --format md", err_bad)

    def test_utc_shortcut(self) -> None:
        code, out, err = self._run([
            "explain", "0 12 * * *",
            "--tz", "America/New_York", "--utc",
            "--next", "1", "--from", "2026-06-01T08:00:00Z", "--json",
        ])
        self.assertEqual((code, err), (EXIT_OK, ""))
        data = json.loads(out)
        self.assertEqual(data["timezone"], "UTC")
        self.assertEqual(data["next_runs"][0]["timestamp"], "2026-06-01T12:00:00+00:00")

        code_a, out_a, err_a = self._run(
            [
                "audit", "-", "--tz", "Europe/Berlin", "--utc",
                "--window", "24h", "--from", "2026-06-01T00:00:00Z", "--json",
            ],
            stdin_text="0 1 * * * /bin/true\n",
        )
        self.assertEqual((code_a, err_a), (EXIT_OK, ""))
        self.assertEqual(json.loads(out_a)["timezone"], "UTC")

    def test_no_color_unit_and_cli(self) -> None:
        tty = _TtyStringIO()
        non_tty = io.StringIO()

        with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=False):
            os.environ.pop("NO_COLOR", None)
            self.assertTrue(_use_color(tty))
            self.assertFalse(_use_color(non_tty))

        with mock.patch.dict(os.environ, {"NO_COLOR": "1", "TERM": "xterm-256color"}, clear=False):
            self.assertFalse(_use_color(tty))

        with mock.patch.dict(os.environ, {"NO_COLOR": "", "TERM": "xterm-256color"}, clear=False):
            self.assertTrue(_use_color(tty))

        with mock.patch.dict(os.environ, {"TERM": "dumb"}, clear=False):
            os.environ.pop("NO_COLOR", None)
            self.assertFalse(_use_color(tty))

        # CLI text output emits ANSI on TTY when NO_COLOR is unset, and suppresses it when NO_COLOR=1.
        tty_on, err_on = _TtyStringIO(), _TtyStringIO()
        with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=False):
            os.environ.pop("NO_COLOR", None)
            with redirect_stdout(tty_on), redirect_stderr(err_on):
                code = main(["explain", "@daily", "--next", "1", "--from", "2026-06-01T10:00:00Z"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("\033[", tty_on.getvalue())

        tty_off, err_off = _TtyStringIO(), _TtyStringIO()
        with mock.patch.dict(os.environ, {"NO_COLOR": "1", "TERM": "xterm-256color"}, clear=False):
            with redirect_stdout(tty_off), redirect_stderr(err_off):
                code = main(["explain", "@daily", "--next", "1", "--from", "2026-06-01T10:00:00Z"])
        self.assertEqual(code, EXIT_OK)
        self.assertNotIn("\033[", tty_off.getvalue())

        # Markdown and JSON never emit ANSI even on a TTY without NO_COLOR.
        tty_md = _TtyStringIO()
        with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}, clear=False):
            os.environ.pop("NO_COLOR", None)
            with redirect_stdout(tty_md):
                code = main(["explain", "@daily", "--next", "1", "--format", "md"])
        self.assertEqual(code, EXIT_OK)
        self.assertNotIn("\033[", tty_md.getvalue())

        # Error output on stderr respects NO_COLOR.
        tty_err = _TtyStringIO()
        with mock.patch.dict(os.environ, {"NO_COLOR": "1", "TERM": "xterm-256color"}, clear=False):
            with redirect_stderr(tty_err):
                code = main(["explain", "99 * * * *"])
        self.assertEqual(code, EXIT_ERROR)
        self.assertNotIn("\033[", tty_err.getvalue())

    def test_markdown_escaping_helpers(self) -> None:
        self.assertEqual(_md_escape("a | b\nc"), "a \\| b c")
        self.assertEqual(_md_code("a | b"), "`a \\| b`")
        self.assertEqual(_md_code("echo `date`"), "`` echo `date` ``")


if __name__ == "__main__":
    unittest.main()
