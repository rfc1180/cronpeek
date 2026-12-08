"""Crontab parser, validator, and schedule collision detector."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo

from cronpeek.cron import CronError, CronExpression

_ENV_LINE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
_WINDOW_TOKEN_RE = re.compile(r"(\d+)([mhdw])", re.IGNORECASE)

_UNIT_SECONDS: dict[str, int] = {
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
}


def parse_window(spec: str) -> timedelta:
    """Parse a human duration string such as '24h', '7d', '60m', '1w', or '1d12h'."""
    cleaned = spec.strip()
    if not cleaned:
        raise CronError("Window duration cannot be empty.")

    pos = 0
    total_seconds = 0
    for match in _WINDOW_TOKEN_RE.finditer(cleaned):
        if match.start() != pos:
            raise CronError(
                f"Invalid window duration {spec!r}. Use formats like '30m', '24h', '7d', or '1w'."
            )
        amount = int(match.group(1))
        unit = match.group(2).lower()
        total_seconds += amount * _UNIT_SECONDS[unit]
        pos = match.end()

    if pos != len(cleaned) or total_seconds <= 0:
        raise CronError(
            f"Invalid window duration {spec!r}. Use positive formats like '30m', '24h', '7d', or '1w'."
        )
    return timedelta(seconds=total_seconds)


@dataclass(frozen=True)
class CrontabJob:
    """A single parsed crontab entry (valid or invalid)."""

    line_number: int
    raw_line: str
    schedule: str
    command: str
    expression: CronExpression | None = None
    explanation: str | None = None
    next_run: datetime | None = None
    is_reboot: bool = False
    error: str | None = None

    @property
    def is_valid(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class Collision:
    """Two or more crontab jobs scheduled at the exact same minute."""

    timestamp: datetime
    jobs: tuple[CrontabJob, ...]


@dataclass(frozen=True)
class AuditReport:
    """Result of auditing a crontab over a lookahead window."""

    start: datetime
    end: datetime
    window: timedelta
    tz_name: str
    jobs: tuple[CrontabJob, ...] = field(default_factory=tuple)
    collisions: tuple[Collision, ...] = field(default_factory=tuple)

    @property
    def valid_jobs(self) -> list[CrontabJob]:
        return [job for job in self.jobs if job.is_valid]

    @property
    def invalid_jobs(self) -> list[CrontabJob]:
        return [job for job in self.jobs if not job.is_valid]

    @property
    def has_errors(self) -> bool:
        return bool(self.invalid_jobs)

    @property
    def has_collisions(self) -> bool:
        return bool(self.collisions)


def _split_crontab_line(line: str) -> tuple[str, str]:
    """Split a non-comment crontab line into (schedule, command)."""
    if line.startswith("@"):
        parts = line.split(None, 1)
        if len(parts) < 2 or not parts[1].strip():
            raise CronError("Missing command after macro schedule.")
        return parts[0], parts[1].strip()

    parts = line.split(None, 5)
    if len(parts) < 6 or not parts[5].strip():
        raise CronError(
            "Expected 5 schedule fields followed by a command."
        )
    return " ".join(parts[:5]), parts[5].strip()


def audit_crontab(
    content: str,
    *,
    window: timedelta = timedelta(hours=24),
    start: datetime | None = None,
    tz: tzinfo | None = None,
    tz_name: str = "UTC",
) -> AuditReport:
    """Parse, validate, and check a crontab string for schedule collisions."""
    if tz is None:
        tz = start.tzinfo if (start and start.tzinfo is not None) else timezone.utc

    if start is None:
        start_dt = datetime.now(tz)
    elif start.tzinfo is None:
        start_dt = start.replace(tzinfo=tz)
    else:
        start_dt = start.astimezone(tz)

    end_dt = start_dt + window

    jobs: list[CrontabJob] = []
    schedule_map: dict[datetime, list[CrontabJob]] = defaultdict(list)

    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _ENV_LINE_RE.match(stripped):
            continue

        try:
            schedule_str, command = _split_crontab_line(stripped)
        except CronError as exc:
            jobs.append(
                CrontabJob(
                    line_number=line_number,
                    raw_line=stripped,
                    schedule="",
                    command="",
                    error=str(exc),
                )
            )
            continue

        if schedule_str.lower() == "@reboot":
            jobs.append(
                CrontabJob(
                    line_number=line_number,
                    raw_line=stripped,
                    schedule=schedule_str,
                    command=command,
                    explanation="At system startup",
                    is_reboot=True,
                )
            )
            continue

        try:
            expr = CronExpression.parse(schedule_str)
        except CronError as exc:
            jobs.append(
                CrontabJob(
                    line_number=line_number,
                    raw_line=stripped,
                    schedule=schedule_str,
                    command=command,
                    error=str(exc),
                )
            )
            continue

        next_list = expr.next_runs(count=1, start=start_dt, tz=tz)
        next_run = next_list[0] if next_list else None
        job = CrontabJob(
            line_number=line_number,
            raw_line=stripped,
            schedule=schedule_str,
            command=command,
            expression=expr,
            explanation=expr.explain(),
            next_run=next_run,
        )
        jobs.append(job)

        for ts in expr.runs_between(start_dt, end_dt, tz=tz):
            schedule_map[ts].append(job)

    collisions = tuple(
        Collision(timestamp=ts, jobs=tuple(colliding))
        for ts, colliding in sorted(schedule_map.items())
        if len(colliding) >= 2
    )

    return AuditReport(
        start=start_dt,
        end=end_dt,
        window=window,
        tz_name=tz_name,
        jobs=tuple(jobs),
        collisions=collisions,
    )
