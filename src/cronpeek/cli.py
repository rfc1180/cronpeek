"""Command-line interface for cronpeek."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence

from cronpeek import __version__
from cronpeek.audit import AuditReport, audit_crontab, parse_window
from cronpeek.cron import (
    CronError,
    CronExpression,
    format_delta,
    parse_iso_datetime,
    resolve_timezone,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_COLLISIONS = 3


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cronpeek",
        description="Explain cron expressions, preview next runs, and detect crontab overlaps.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # explain
    explain_p = subparsers.add_parser(
        "explain",
        help="Explain a cron expression and list upcoming runs.",
    )
    explain_p.add_argument(
        "expression",
        help='Cron expression (e.g. "*/15 9-17 * * MON-FRI" or "@daily").',
    )
    explain_p.add_argument(
        "--next",
        dest="next_count",
        type=int,
        default=5,
        metavar="N",
        help="Number of upcoming runs to show (default: 5).",
    )
    explain_p.add_argument(
        "--tz",
        default="UTC",
        help="IANA timezone name (default: UTC).",
    )
    explain_p.add_argument(
        "--from",
        dest="from_dt",
        default=None,
        metavar="ISO_DATETIME",
        help="Reference timestamp in ISO-8601 format (default: now).",
    )
    explain_p.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output machine-readable JSON.",
    )

    # audit
    audit_p = subparsers.add_parser(
        "audit",
        help="Validate a crontab file and detect overlapping job schedules.",
    )
    audit_p.add_argument(
        "file",
        help="Path to a crontab file, or '-' to read from stdin.",
    )
    audit_p.add_argument(
        "--window",
        default="24h",
        help="Lookahead window for overlap detection, e.g. 60m, 24h, 7d (default: 24h).",
    )
    audit_p.add_argument(
        "--tz",
        default="UTC",
        help="IANA timezone name (default: UTC).",
    )
    audit_p.add_argument(
        "--from",
        dest="from_dt",
        default=None,
        metavar="ISO_DATETIME",
        help="Reference start timestamp in ISO-8601 format (default: now).",
    )
    audit_p.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Output machine-readable JSON.",
    )

    return parser


def _cmd_explain(args: argparse.Namespace) -> int:
    tz = resolve_timezone(args.tz)
    start = (
        parse_iso_datetime(args.from_dt, tz)
        if args.from_dt is not None
        else datetime.now(tz)
    )
    expr = CronExpression.parse(args.expression)
    runs = expr.next_runs(count=args.next_count, start=start, tz=tz)
    explanation = expr.explain()

    if args.as_json:
        payload = {
            "expression": expr.raw,
            "normalized": expr.normalized,
            "explanation": explanation,
            "timezone": args.tz,
            "from": start.isoformat(),
            "next_runs": [
                {
                    "timestamp": ts.isoformat(),
                    "relative": format_delta(ts - start),
                }
                for ts in runs
            ],
        }
        print(json.dumps(payload, indent=2))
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
            ts_str = ts.strftime("%Y-%m-%d %H:%M %Z")
            rel = format_delta(ts - start)
            print(f"  {idx}. {ts_str}  ({rel})")
    return EXIT_OK


def _format_audit_json(report: AuditReport, window_spec: str) -> str:
    payload = {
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
                "line": job.line_number,
                "schedule": job.schedule,
                "command": job.command,
                "valid": job.is_valid,
                "explanation": job.explanation,
                "next_run": job.next_run.isoformat() if job.next_run else None,
                "is_reboot": job.is_reboot,
                "error": job.error,
            }
            for job in report.jobs
        ],
        "collisions": [
            {
                "timestamp": col.timestamp.isoformat(),
                "jobs": [
                    {
                        "line": job.line_number,
                        "schedule": job.schedule,
                        "command": job.command,
                    }
                    for job in col.jobs
                ],
            }
            for col in report.collisions
        ],
    }
    return json.dumps(payload, indent=2)


def _print_audit_text(report: AuditReport, window_spec: str, source: str) -> None:
    print(
        f"Crontab audit: {source}  "
        f"(window: {window_spec}, timezone: {report.tz_name})"
    )
    print(
        f"Jobs: {len(report.jobs)} total, "
        f"{len(report.valid_jobs)} valid, "
        f"{len(report.invalid_jobs)} invalid, "
        f"{len(report.collisions)} collision(s)"
    )

    if report.jobs:
        print("\nJobs:")
        for job in report.jobs:
            if not job.is_valid:
                print(f"  [ERR] line {job.line_number}: {job.raw_line}")
                print(f"        -> {job.error}")
            else:
                next_str = (
                    job.next_run.strftime("%Y-%m-%d %H:%M %Z")
                    if job.next_run
                    else "on reboot" if job.is_reboot else "none"
                )
                print(f"  [OK]  line {job.line_number}: {job.schedule}  {job.command}")
                print(f"        {job.explanation}  |  next: {next_str}")

    if report.collisions:
        print(f"\nCollisions within {window_spec}:")
        for col in report.collisions:
            ts_str = col.timestamp.strftime("%Y-%m-%d %H:%M %Z")
            print(f"  ! {ts_str} ({len(col.jobs)} jobs overlap):")
            for job in col.jobs:
                print(f"      line {job.line_number}: {job.command}")
    elif not report.has_errors:
        print(f"\nNo schedule collisions detected within {window_spec}.")


def _cmd_audit(args: argparse.Namespace) -> int:
    tz = resolve_timezone(args.tz)
    window = parse_window(args.window)
    start = (
        parse_iso_datetime(args.from_dt, tz)
        if args.from_dt is not None
        else datetime.now(tz)
    )

    if args.file == "-":
        content = sys.stdin.read()
        source = "<stdin>"
    else:
        path = Path(args.file)
        if not path.is_file():
            raise CronError(f"Crontab file not found: {args.file}")
        content = path.read_text(encoding="utf-8")
        source = args.file

    report = audit_crontab(
        content,
        window=window,
        start=start,
        tz=tz,
        tz_name=args.tz,
    )

    if args.as_json:
        print(_format_audit_json(report, args.window))
    else:
        _print_audit_text(report, args.window, source)

    if report.has_errors:
        return EXIT_ERROR
    if report.has_collisions:
        return EXIT_COLLISIONS
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning a process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "explain":
            return _cmd_explain(args)
        if args.command == "audit":
            return _cmd_audit(args)
    except CronError as exc:
        print(f"cronpeek: error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"cronpeek: error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
