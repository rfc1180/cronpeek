"""End-to-end CLI tests for cronpeek."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from cronpeek.cli import EXIT_COLLISIONS, EXIT_ERROR, EXIT_OK, main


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


if __name__ == "__main__":
    unittest.main()
