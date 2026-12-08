"""Command-line interface for cronpeek."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

from cronpeek import __version__
from cronpeek.cron import (
    AuditReport,
    CronError,
    CronExpression,
    audit_crontab,
    format_delta,
    parse_iso_datetime,
    parse_window,
    resolve_timezone,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_COLLISIONS = 3

_TOP_LEVEL_TOKENS = frozenset({"explain", "audit", "-h", "--help", "-V", "--version"})


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tz", default="UTC", help="IANA timezone name (default: UTC).")
    p.add_argument(
        "--from", dest="from_dt", default=None, metavar="ISO_DATETIME",
        help="Reference timestamp in ISO-8601 format (default: now).",
    )
    p.add_argument("--json", dest="as_json", action="store_true", help="Output JSON.")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cronpeek",
        usage='cronpeek "<expr>" [options]\n       cronpeek {explain,audit} ...',
        description="Explain cron expressions, preview next runs, and detect crontab overlaps.",
        epilog=(
            "examples:\n"
            '  cronpeek "*/15 9-17 * * MON-FRI" --next 4 --tz America/New_York\n'
            '  cronpeek "@daily" --json\n'
            "  cronpeek audit /etc/crontab --window 24h"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    explain_p = sub.add_parser("explain", help="Explain a cron expression and list upcoming runs.")
    explain_p.add_argument("expression", help='Cron expression (e.g. "*/15 9-17 * * MON-FRI" or "@daily").')
    explain_p.add_argument(
        "--next", dest="next_count", type=int, default=5, metavar="N",
        help="Number of upcoming runs to show (default: 5).",
    )
    _add_common_flags(explain_p)

    audit_p = sub.add_parser("audit", help="Validate a crontab file and detect overlapping jobs.")
    audit_p.add_argument("file", help="Path to a crontab file, or '-' to read from stdin.")
    audit_p.add_argument(
        "--window", default="24h",
        help="Lookahead window for overlaps, e.g. 60m, 24h, 7d (default: 24h).",
    )
    _add_common_flags(audit_p)

    return parser


def _cmd_explain(args: argparse.Namespace) -> int:
    tz = resolve_timezone(args.tz)
    start = parse_iso_datetime(args.from_dt, tz) if args.from_dt is not None else datetime.now(tz)
    expr = CronExpression.parse(args.expression)
    runs = expr.next_runs(count=args.next_count, start=start, tz=tz)
    explanation = expr.explain()

    if args.as_json:
        print(json.dumps({
            "expression": expr.raw,
            "normalized": expr.normalized,
            "explanation": explanation,
            "timezone": args.tz,
            "from": start.isoformat(),
            "next_runs": [
                {"timestamp": ts.isoformat(), "relative": format_delta(ts - start)}
                for ts in runs
            ],
        }, indent=2))
        return EXIT_OK

    print(f"Expression : {expr.raw}")
    if expr.normalized != expr.raw:
        print(f"Normalized : {expr.normalized}")
    print(f"Schedule   : {explanation}")
    print(f"Timezone   : {args.tz}")
    if args.next_count > 0:
        print(f"\nNext {len(runs)} run(s):")
        if not runs:
            print("  (no upcoming runs found — date combination never occurs)")
        for idx, ts in enumerate(runs, start=1):
            print(f"  {idx}. {ts.strftime('%Y-%m-%d %H:%M %Z')}  ({format_delta(ts - start)})")
    return EXIT_OK


def _format_audit_json(report: AuditReport, window_spec: str) -> str:
    return json.dumps({
        "timezone": report.tz_name,
        "window": window_spec,
        "start": report.start.isoformat(),
        "end": report.end.isoformat(),
        "summary": {
            "total_jobs": len(report.jobs),
            "valid_jobs": len(report.valid_jobs),
            "invalid_jobs": len(report.invalid_jobs),
            "collisions": len(report.collisions),
        },
        "jobs": [
            {
                "line": j.line_number,
                "schedule": j.schedule,
                "command": j.command,
                "valid": j.is_valid,
                "explanation": j.explanation,
                "next_run": j.next_run.isoformat() if j.next_run else None,
                "is_reboot": j.is_reboot,
                "error": j.error,
            }
            for j in report.jobs
        ],
        "collisions": [
            {
                "timestamp": col.timestamp.isoformat(),
                "jobs": [
                    {"line": j.line_number, "schedule": j.schedule, "command": j.command}
                    for j in col.jobs
                ],
            }
            for col in report.collisions
        ],
    }, indent=2)


def _print_audit_text(report: AuditReport, window_spec: str, source: str) -> None:
    print(f"Crontab audit: {source}  (window: {window_spec}, timezone: {report.tz_name})")
    print(
        f"Jobs: {len(report.jobs)} total, {len(report.valid_jobs)} valid, "
        f"{len(report.invalid_jobs)} invalid, {len(report.collisions)} collision(s)"
    )
    if report.jobs:
        print("\nJobs:")
        for job in report.jobs:
            if not job.is_valid:
                print(f"  [ERR] line {job.line_number}: {job.raw_line}\n        -> {job.error}")
            else:
                next_str = (
                    job.next_run.strftime("%Y-%m-%d %H:%M %Z")
                    if job.next_run
                    else ("on reboot" if job.is_reboot else "none")
                )
                print(f"  [OK]  line {job.line_number}: {job.schedule}  {job.command}")
                print(f"        {job.explanation}  |  next: {next_str}")

    if report.collisions:
        print(f"\nCollisions within {window_spec}:")
        for col in report.collisions:
            print(f"  ! {col.timestamp.strftime('%Y-%m-%d %H:%M %Z')} ({len(col.jobs)} jobs overlap):")
            for job in col.jobs:
                print(f"      line {job.line_number}: {job.command}")
    elif not report.has_errors:
        print(f"\nNo schedule collisions detected within {window_spec}.")


def _cmd_audit(args: argparse.Namespace) -> int:
    tz = resolve_timezone(args.tz)
    window = parse_window(args.window)
    start = parse_iso_datetime(args.from_dt, tz) if args.from_dt is not None else datetime.now(tz)

    if args.file == "-":
        content, source = sys.stdin.read(), "<stdin>"
    else:
        path = Path(args.file)
        if not path.is_file():
            raise CronError(f"Crontab file not found: {args.file}")
        content, source = path.read_text(encoding="utf-8"), args.file

    report = audit_crontab(content, window=window, start=start, tz=tz, tz_name=args.tz)
    if args.as_json:
        print(_format_audit_json(report, args.window))
    else:
        _print_audit_text(report, args.window, source)

    if report.has_errors:
        return EXIT_ERROR
    return EXIT_COLLISIONS if report.has_collisions else EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning a process exit code."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] not in _TOP_LEVEL_TOKENS:
        raw_argv = ["explain", *raw_argv]

    args = _build_parser().parse_args(raw_argv)
    try:
        return _cmd_explain(args) if args.command == "explain" else _cmd_audit(args)
    except (CronError, OSError) as exc:
        print(f"cronpeek: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
