"""Command-line interface for cronpeek."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Sequence, TextIO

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
_VALID_FORMATS = ("text", "json", "md")

_ANSI_RESET = "\033[0m"
_ANSI_BOLD = "\033[1m"
_ANSI_RED = "\033[31m"
_ANSI_GREEN = "\033[32m"
_ANSI_YELLOW = "\033[33m"
_ANSI_CYAN = "\033[36m"


def _use_color(stream: TextIO | None = None) -> bool:
    """Return True when ANSI color output is permitted for stream (honors NO_COLOR)."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    target = sys.stdout if stream is None else stream
    return hasattr(target, "isatty") and bool(target.isatty())


def _style(text: str, code: str, *, color: bool) -> str:
    return f"{code}{text}{_ANSI_RESET}" if color else text


def _md_escape(text: str) -> str:
    """Escape text for safe inclusion inside a Markdown table cell."""
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _md_code(text: str) -> str:
    """Wrap text in Markdown inline code, escaping pipes for table cells."""
    escaped = text.replace("|", "\\|").replace("\n", " ")
    if "`" in escaped:
        return f"`` {escaped} ``"
    return f"`{escaped}`"


def _resolve_output_format(args: argparse.Namespace) -> str:
    if args.as_json:
        if args.output_format is not None and args.output_format != "json":
            raise CronError(f"Cannot combine --json with --format {args.output_format}")
        return "json"
    return args.output_format or "text"


def _resolve_tz_name(args: argparse.Namespace) -> str:
    return "UTC" if args.utc else args.tz


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tz", default="UTC", help="IANA timezone name (default: UTC).")
    p.add_argument("--utc", action="store_true", help="Use UTC timezone (shortcut for --tz UTC).")
    p.add_argument(
        "--from", dest="from_dt", default=None, metavar="ISO_DATETIME",
        help="Reference timestamp in ISO-8601 format (default: now).",
    )
    p.add_argument(
        "--format", dest="output_format", choices=_VALID_FORMATS, default=None,
        help="Output format: text, json, or md (default: text).",
    )
    p.add_argument("--json", dest="as_json", action="store_true", help="Output JSON (alias for --format json).")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cronpeek",
        usage='cronpeek "<expr>" [options]\n       cronpeek {explain,audit} ...',
        description="Explain cron expressions, preview next runs, and detect crontab overlaps.",
        epilog=(
            "examples:\n"
            '  cronpeek "*/15 9-17 * * MON-FRI" --next 4 --tz America/New_York\n'
            '  cronpeek "@daily" --utc --format md\n'
            "  cronpeek audit /etc/crontab --window 24h --format md"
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


def _format_explain_md(
    expr: CronExpression,
    explanation: str,
    tz_name: str,
    start: datetime,
    runs: Sequence[datetime],
    next_count: int,
) -> str:
    lines = [
        f"**Expression:** {_md_code(expr.raw)}",
    ]
    if expr.normalized != expr.raw:
        lines.append(f"**Normalized:** {_md_code(expr.normalized)}")
    lines.append(f"**Schedule:** {explanation}")
    lines.append(f"**Timezone:** `{tz_name}`")

    if next_count > 0:
        lines.append("")
        if not runs:
            lines.append("_No upcoming runs found — date combination never occurs._")
        else:
            lines.append("| # | Next Run | Relative |")
            lines.append("| --- | --- | --- |")
            for idx, ts in enumerate(runs, start=1):
                lines.append(
                    f"| {idx} | {ts.strftime('%Y-%m-%d %H:%M %Z')} | {format_delta(ts - start)} |"
                )
    return "\n".join(lines)


def _cmd_explain(args: argparse.Namespace) -> int:
    output_format = _resolve_output_format(args)
    tz_name = _resolve_tz_name(args)
    tz = resolve_timezone(tz_name)
    start = parse_iso_datetime(args.from_dt, tz) if args.from_dt is not None else datetime.now(tz)
    expr = CronExpression.parse(args.expression)
    runs = expr.next_runs(count=args.next_count, start=start, tz=tz)
    explanation = expr.explain()

    if output_format == "json":
        print(json.dumps({
            "expression": expr.raw,
            "normalized": expr.normalized,
            "explanation": explanation,
            "timezone": tz_name,
            "from": start.isoformat(),
            "next_runs": [
                {"timestamp": ts.isoformat(), "relative": format_delta(ts - start)}
                for ts in runs
            ],
        }, indent=2))
        return EXIT_OK

    if output_format == "md":
        print(_format_explain_md(expr, explanation, tz_name, start, runs, args.next_count))
        return EXIT_OK

    color = _use_color(sys.stdout)
    print(f"{_style('Expression', _ANSI_BOLD, color=color)} : {_style(expr.raw, _ANSI_CYAN, color=color)}")
    if expr.normalized != expr.raw:
        print(f"{_style('Normalized', _ANSI_BOLD, color=color)} : {expr.normalized}")
    print(f"{_style('Schedule', _ANSI_BOLD, color=color)}   : {explanation}")
    print(f"{_style('Timezone', _ANSI_BOLD, color=color)}   : {tz_name}")
    if args.next_count > 0:
        print(f"\n{_style(f'Next {len(runs)} run(s):', _ANSI_BOLD, color=color)}")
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


def _format_audit_md(report: AuditReport, window_spec: str, source: str) -> str:
    lines = [
        f"### Crontab Audit: {_md_code(source)}",
        "",
        f"- **Window:** `{window_spec}` | **Timezone:** `{report.tz_name}`",
        (
            f"- **Jobs:** {len(report.jobs)} total, {len(report.valid_jobs)} valid, "
            f"{len(report.invalid_jobs)} invalid, {len(report.collisions)} collision(s)"
        ),
    ]

    if report.jobs:
        lines.extend([
            "",
            "| Line | Status | Schedule | Explanation | Next Run | Command |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for job in report.jobs:
            if not job.is_valid:
                lines.append(
                    f"| {job.line_number} | ERR | — | {_md_escape(job.error or 'Invalid entry')} "
                    f"| — | {_md_code(job.raw_line)} |"
                )
            else:
                next_str = (
                    job.next_run.strftime("%Y-%m-%d %H:%M %Z")
                    if job.next_run
                    else ("on reboot" if job.is_reboot else "none")
                )
                lines.append(
                    f"| {job.line_number} | OK | {_md_code(job.schedule)} "
                    f"| {_md_escape(job.explanation)} | {next_str} | {_md_code(job.command)} |"
                )

    if report.collisions:
        lines.extend([
            "",
            f"#### Collisions within `{window_spec}`",
            "",
            "| Timestamp | Overlapping Jobs |",
            "| --- | --- |",
        ])
        for col in report.collisions:
            jobs_desc = ", ".join(
                f"line {job.line_number}: {_md_code(job.command)}" for job in col.jobs
            )
            lines.append(f"| {col.timestamp.strftime('%Y-%m-%d %H:%M %Z')} | {jobs_desc} |")
    elif not report.has_errors:
        lines.extend(["", f"No schedule collisions detected within `{window_spec}`."])

    return "\n".join(lines)


def _print_audit_text(report: AuditReport, window_spec: str, source: str) -> None:
    color = _use_color(sys.stdout)
    header = f"Crontab audit: {source}  (window: {window_spec}, timezone: {report.tz_name})"
    print(_style(header, _ANSI_BOLD, color=color))
    print(
        f"Jobs: {len(report.jobs)} total, {len(report.valid_jobs)} valid, "
        f"{len(report.invalid_jobs)} invalid, {len(report.collisions)} collision(s)"
    )
    if report.jobs:
        print(f"\n{_style('Jobs:', _ANSI_BOLD, color=color)}")
        for job in report.jobs:
            if not job.is_valid:
                tag = _style("[ERR]", _ANSI_RED, color=color)
                print(f"  {tag} line {job.line_number}: {job.raw_line}\n        -> {job.error}")
            else:
                next_str = (
                    job.next_run.strftime("%Y-%m-%d %H:%M %Z")
                    if job.next_run
                    else ("on reboot" if job.is_reboot else "none")
                )
                tag = _style("[OK] ", _ANSI_GREEN, color=color)
                print(f"  {tag} line {job.line_number}: {job.schedule}  {job.command}")
                print(f"        {job.explanation}  |  next: {next_str}")

    if report.collisions:
        print(f"\n{_style(f'Collisions within {window_spec}:', _ANSI_YELLOW, color=color)}")
        for col in report.collisions:
            bang = _style("!", _ANSI_YELLOW, color=color)
            print(f"  {bang} {col.timestamp.strftime('%Y-%m-%d %H:%M %Z')} ({len(col.jobs)} jobs overlap):")
            for job in col.jobs:
                print(f"      line {job.line_number}: {job.command}")
    elif not report.has_errors:
        msg = f"No schedule collisions detected within {window_spec}."
        print(f"\n{_style(msg, _ANSI_GREEN, color=color)}")


def _cmd_audit(args: argparse.Namespace) -> int:
    output_format = _resolve_output_format(args)
    tz_name = _resolve_tz_name(args)
    tz = resolve_timezone(tz_name)
    window = parse_window(args.window)
    start = parse_iso_datetime(args.from_dt, tz) if args.from_dt is not None else datetime.now(tz)

    if args.file == "-":
        content, source = sys.stdin.read(), "<stdin>"
    else:
        path = Path(args.file)
        if not path.is_file():
            raise CronError(f"Crontab file not found: {args.file}")
        content, source = path.read_text(encoding="utf-8"), args.file

    report = audit_crontab(content, window=window, start=start, tz=tz, tz_name=tz_name)
    if output_format == "json":
        print(_format_audit_json(report, args.window))
    elif output_format == "md":
        print(_format_audit_md(report, args.window, source))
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
        color = _use_color(sys.stderr)
        prefix = _style("cronpeek: error:", _ANSI_RED, color=color)
        print(f"{prefix} {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
