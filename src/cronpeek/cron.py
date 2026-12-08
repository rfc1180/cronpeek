"""Core cron expression parser, scheduler, explainer, and crontab auditor."""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MACROS: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

MONTHS = (
    "",
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

MONTH_NAMES: dict[str, int] = {m[:3].upper(): i for i, m in enumerate(MONTHS) if i}
DOW_NAMES: dict[str, int] = {d[:3].upper(): i for i, d in enumerate(WEEKDAYS)}

_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*=")
_WINDOW_RE = re.compile(r"(\d+)([mhdw])", re.IGNORECASE)
_UNIT_SECONDS = {"m": 60, "h": 3600, "d": 86400, "w": 604800}


class CronError(ValueError):
    """Raised when a cron expression, timezone, timestamp, or window is invalid."""


def resolve_timezone(tz_name: str) -> ZoneInfo:
    """Resolve an IANA timezone name (or 'UTC') to a ZoneInfo object."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise CronError(f"Unknown timezone: {tz_name!r}") from exc
    except Exception as exc:
        raise CronError(f"Invalid timezone: {tz_name!r}") from exc


def parse_iso_datetime(value: str, tz: tzinfo) -> datetime:
    """Parse an ISO-8601 datetime string (including trailing 'Z') into `tz`."""
    raw = value.strip()
    if not raw:
        raise CronError("Empty datetime value.")
    normalized = f"{raw[:-1]}+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CronError(f"Invalid ISO datetime: {value!r}") from exc
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)


def parse_window(spec: str) -> timedelta:
    """Parse a positive duration such as '30m', '24h', '7d', '1w', or '1d12h'."""
    cleaned = spec.strip()
    pos = total_seconds = 0
    for match in _WINDOW_RE.finditer(cleaned):
        if match.start() != pos:
            break
        total_seconds += int(match.group(1)) * _UNIT_SECONDS[match.group(2).lower()]
        pos = match.end()
    if not cleaned or pos != len(cleaned) or total_seconds <= 0:
        raise CronError(
            f"Invalid window duration {spec!r}. Use formats like '30m', '24h', '7d', or '1w'."
        )
    return timedelta(seconds=total_seconds)


def format_delta(delta: timedelta) -> str:
    """Format a positive timedelta as a concise relative string (e.g. 'in 2h 15m')."""
    total_seconds = int(delta.total_seconds())
    if total_seconds <= 0:
        return "now"
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    years, days = divmod(days, 365)

    parts = [
        f"{val}{unit}"
        for val, unit in ((years, "y"), (days, "d"), (hours, "h"), (minutes, "m"))
        if val
    ][:2]
    return "in " + " ".join(parts or [f"{seconds}s"])


def _resolve_start(start: datetime | None, tz: tzinfo | None) -> tuple[datetime, tzinfo]:
    if tz is None:
        tz = start.tzinfo if (start and start.tzinfo is not None) else timezone.utc
    if start is None:
        return datetime.now(tz), tz
    return (start.replace(tzinfo=tz) if start.tzinfo is None else start.astimezone(tz)), tz


@dataclass(frozen=True)
class CronField:
    """Parsed values and metadata for a single cron field."""

    raw: str
    values: frozenset[int]
    is_wildcard: bool

    @property
    def sorted_values(self) -> list[int]:
        return sorted(self.values)


def _parse_token(
    token: str,
    min_val: int,
    max_val: int,
    field_name: str,
    names: dict[str, int] | None,
    allow_seven: bool,
) -> int:
    if names and token.upper() in names:
        return names[token.upper()]
    if not token.isdigit():
        raise CronError(f"Invalid {field_name} value: {token!r}")
    val = int(token)
    upper = 7 if allow_seven else max_val
    if not (min_val <= val <= upper):
        raise CronError(f"{field_name} value {val} out of range ({min_val}-{upper})")
    return val


def _parse_field(
    raw: str,
    min_val: int,
    max_val: int,
    field_name: str,
    names: dict[str, int] | None = None,
    allow_seven: bool = False,
) -> CronField:
    if not raw:
        raise CronError(f"Empty {field_name} field.")

    values: set[int] = set()
    for part in raw.split(","):
        if not part:
            raise CronError(f"Empty list item in {field_name} field: {raw!r}")

        has_step = "/" in part
        if has_step:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1].isdigit() or int(pieces[1]) <= 0:
                raise CronError(f"Invalid step syntax in {field_name} field: {part!r}")
            base, step = pieces[0], int(pieces[1])
        else:
            base, step = part, 1

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0] or not bounds[1]:
                raise CronError(f"Invalid range in {field_name} field: {base!r}")
            start = _parse_token(bounds[0], min_val, max_val, field_name, names, allow_seven)
            end = _parse_token(bounds[1], min_val, max_val, field_name, names, allow_seven)
            if allow_seven:
                if end == 0 and start > 0:
                    end = 7  # Support FRI-SUN (5-0 -> 5-7)
                if start == 7:
                    start = 0
            if start > end:
                raise CronError(f"Range start {start} exceeds end {end} in {field_name}: {base!r}")
        else:
            start = _parse_token(base, min_val, max_val, field_name, names, allow_seven)
            if allow_seven and start == 7:
                start = 0
            end = max_val if has_step else start

        for v in range(start, end + 1, step):
            values.add(0 if (allow_seven and v == 7) else v)

    return CronField(raw=raw, values=frozenset(values), is_wildcard=(raw == "*"))


def _wall_time_exists(dt: datetime) -> bool:
    """Return True if the local wall-clock datetime exists (not in a DST gap)."""
    rt = dt.astimezone(timezone.utc).astimezone(dt.tzinfo)
    return (rt.year, rt.month, rt.day, rt.hour, rt.minute) == (
        dt.year, dt.month, dt.day, dt.hour, dt.minute
    )


def _format_list(items: list[str]) -> str:
    if len(items) <= 1:
        return items[0] if items else ""
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def _contiguous_runs(values: list[int]) -> list[tuple[int, int]]:
    if not values:
        return []
    runs: list[tuple[int, int]] = []
    start = prev = values[0]
    for v in values[1:]:
        if v == prev + 1:
            prev = v
        else:
            runs.append((start, prev))
            start = prev = v
    runs.append((start, prev))
    return runs


def _step_of(field: CronField) -> int | None:
    if field.raw.startswith("*/") and "," not in field.raw and field.raw[2:].isdigit():
        return int(field.raw[2:])
    return None


def _describe_names(values: list[int], labels: tuple[str, ...]) -> str:
    parts: list[str] = []
    for a, b in _contiguous_runs(values):
        if a == b:
            parts.append(labels[a])
        elif b - a == 1:
            parts.extend((labels[a], labels[b]))
        else:
            parts.append(f"{labels[a]} through {labels[b]}")
    return _format_list(parts)


@dataclass(frozen=True)
class CronExpression:
    """Parsed 5-field Vixie cron expression."""

    raw: str
    normalized: str
    minute: CronField
    hour: CronField
    day_of_month: CronField
    month: CronField
    day_of_week: CronField

    @classmethod
    def parse(cls, expression: str) -> CronExpression:
        """Parse a standard 5-field cron expression or macro."""
        cleaned = " ".join(expression.strip().split())
        if not cleaned:
            raise CronError("Cron expression cannot be empty.")

        lower = cleaned.lower()
        if lower == "@reboot":
            raise CronError("@reboot runs once at system startup and has no recurring schedule.")
        if lower in MACROS:
            normalized = MACROS[lower]
        elif lower.startswith("@"):
            raise CronError(f"Unsupported cron macro: {cleaned!r}")
        else:
            normalized = cleaned

        fields = normalized.split(" ")
        if len(fields) != 5:
            raise CronError(
                f"Expected 5 fields (minute hour day-of-month month day-of-week), "
                f"got {len(fields)} in {expression!r}."
            )

        return cls(
            raw=cleaned,
            normalized=normalized,
            minute=_parse_field(fields[0], 0, 59, "minute"),
            hour=_parse_field(fields[1], 0, 23, "hour"),
            day_of_month=_parse_field(fields[2], 1, 31, "day-of-month"),
            month=_parse_field(fields[3], 1, 12, "month", names=MONTH_NAMES),
            day_of_week=_parse_field(
                fields[4], 0, 6, "day-of-week", names=DOW_NAMES, allow_seven=True
            ),
        )

    def _day_matches(self, year: int, month: int, day: int) -> bool:
        dom_ok = day in self.day_of_month.values
        dow_ok = ((calendar.weekday(year, month, day) + 1) % 7) in self.day_of_week.values
        if not self.day_of_month.is_wildcard and not self.day_of_week.is_wildcard:
            return dom_ok or dow_ok  # Vixie cron OR semantics
        return dom_ok and dow_ok

    def matches(self, dt: datetime) -> bool:
        """Return True if `dt` matches this cron expression."""
        return (
            dt.minute in self.minute.values
            and dt.hour in self.hour.values
            and dt.month in self.month.values
            and self._day_matches(dt.year, dt.month, dt.day)
        )

    def next_runs(
        self,
        count: int = 5,
        start: datetime | None = None,
        tz: tzinfo | None = None,
        max_years: int = 28,
    ) -> list[datetime]:
        """Return up to `count` scheduled run timestamps strictly after `start`."""
        if count < 0:
            raise CronError("count must be >= 0.")
        if count == 0:
            return []

        base, tz = _resolve_start(start, tz)
        cursor = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
        year_limit = cursor.year + max_years

        months = self.month.sorted_values
        hours = self.hour.sorted_values
        minutes = self.minute.sorted_values
        year, month, day, hour, minute = (
            cursor.year, cursor.month, cursor.day, cursor.hour, cursor.minute
        )
        results: list[datetime] = []

        while len(results) < count and year <= year_limit:
            if month not in self.month.values:
                nxt = next((m for m in months if m > month), None)
                if nxt is not None:
                    month = nxt
                else:
                    year += 1
                    month = months[0]
                day, hour, minute = 1, hours[0], minutes[0]
                continue

            days_in_month = calendar.monthrange(year, month)[1]
            if day > days_in_month or not self._day_matches(year, month, day):
                nxt_day = next(
                    (d for d in range(day + 1, days_in_month + 1) if self._day_matches(year, month, d)),
                    None,
                )
                if nxt_day is not None:
                    day = nxt_day
                else:
                    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
                    day = 1
                hour, minute = hours[0], minutes[0]
                continue

            if hour not in self.hour.values:
                nxt_h = next((h for h in hours if h > hour), None)
                if nxt_h is not None:
                    hour = nxt_h
                else:
                    day += 1
                    hour = hours[0]
                minute = minutes[0]
                continue

            if minute not in self.minute.values:
                nxt_m = next((m for m in minutes if m > minute), None)
                if nxt_m is not None:
                    minute = nxt_m
                else:
                    hour += 1
                    minute = minutes[0]
                continue

            candidate = datetime(year, month, day, hour, minute, tzinfo=tz)
            if _wall_time_exists(candidate):
                results.append(candidate)

            minute += 1
            if minute > 59:
                minute, hour = 0, hour + 1
                if hour > 23:
                    hour, day = 0, day + 1

        return results

    def runs_between(
        self, start: datetime, end: datetime, tz: tzinfo | None = None
    ) -> list[datetime]:
        """Return all scheduled runs in the half-open interval (start, end]."""
        start_dt, tz = _resolve_start(start, tz)
        end_dt, _ = _resolve_start(end, tz)
        if end_dt <= start_dt:
            return []

        results: list[datetime] = []
        cursor = start_dt
        while batch := self.next_runs(count=64, start=cursor, tz=tz):
            for ts in batch:
                if ts > end_dt:
                    return results
                results.append(ts)
            cursor = batch[-1]
        return results

    def explain(self) -> str:
        """Return a plain-English description of this cron expression."""
        parts: list[str] = []
        min_vals, hour_vals = self.minute.sorted_values, self.hour.sorted_values
        min_step, hour_step = _step_of(self.minute), _step_of(self.hour)

        if self.minute.is_wildcard and self.hour.is_wildcard:
            parts.append("Every minute")
        elif min_step and self.hour.is_wildcard:
            parts.append("Every minute" if min_step == 1 else f"Every {min_step} minutes")
        elif len(min_vals) == 1 and len(hour_vals) == 1:
            parts.append(f"At {hour_vals[0]:02d}:{min_vals[0]:02d}")
        elif len(min_vals) == 1 and self.hour.is_wildcard:
            parts.append(
                "Every hour, on the hour"
                if min_vals[0] == 0
                else f"At minute {min_vals[0]} past every hour"
            )
        elif len(min_vals) == 1 and hour_step:
            unit = "hour" if hour_step == 1 else f"{hour_step} hours"
            parts.append(
                f"Every {unit}" if min_vals[0] == 0 else f"At minute {min_vals[0]}, every {unit}"
            )
        else:
            if self.minute.is_wildcard:
                parts.append("Every minute")
            elif min_step:
                parts.append(f"Every {min_step} minutes")
            else:
                runs = [f"{a}-{b}" if a != b else str(a) for a, b in _contiguous_runs(min_vals)]
                label = "At minute" if len(min_vals) == 1 else "At minutes"
                parts.append(f"{label} {_format_list(runs)}")

            if not self.hour.is_wildcard:
                if hour_step:
                    parts.append(f"every {hour_step} hours")
                else:
                    h_runs = _contiguous_runs(hour_vals)
                    if len(h_runs) == 1 and h_runs[0][0] != h_runs[0][1]:
                        a, b = h_runs[0]
                        parts.append(f"between {a:02d}:00 and {b:02d}:59")
                    else:
                        h_strs = [
                            f"{a:02d}:00-{b:02d}:59" if a != b else f"{a:02d}:00"
                            for a, b in h_runs
                        ]
                        parts.append(f"during {_format_list(h_strs)}")

        dom_clause: str | None = None
        if not self.day_of_month.is_wildcard:
            if dom_step := _step_of(self.day_of_month):
                dom_clause = f"every {dom_step} days"
            else:
                dom_runs = [
                    f"{a}-{b}" if a != b else str(a)
                    for a, b in _contiguous_runs(self.day_of_month.sorted_values)
                ]
                label = "day" if len(self.day_of_month.values) == 1 else "days"
                dom_clause = f"on {label} {_format_list(dom_runs)} of the month"

        dow_clause: str | None = None
        if not self.day_of_week.is_wildcard:
            dow_vals = self.day_of_week.sorted_values
            if dow_vals == [1, 2, 3, 4, 5]:
                dow_clause = "Monday through Friday"
            elif dow_vals == [0, 6]:
                dow_clause = "on weekends (Saturday and Sunday)"
            else:
                dow_clause = f"on {_describe_names(dow_vals, WEEKDAYS)}"

        if dom_clause and dow_clause:
            parts.append(f"{dom_clause} or {dow_clause}")
        elif dom_clause or dow_clause:
            parts.append(dom_clause or dow_clause or "")

        if not self.month.is_wildcard:
            if month_step := _step_of(self.month):
                parts.append(f"every {month_step} months")
            else:
                parts.append(f"in {_describe_names(self.month.sorted_values, MONTHS)}")

        return ", ".join(parts)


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
    jobs: tuple[CrontabJob, ...] = ()
    collisions: tuple[Collision, ...] = ()

    @property
    def valid_jobs(self) -> list[CrontabJob]:
        return [j for j in self.jobs if j.is_valid]

    @property
    def invalid_jobs(self) -> list[CrontabJob]:
        return [j for j in self.jobs if not j.is_valid]

    @property
    def has_errors(self) -> bool:
        return any(not j.is_valid for j in self.jobs)

    @property
    def has_collisions(self) -> bool:
        return bool(self.collisions)


def _split_crontab_line(line: str) -> tuple[str, str]:
    if line.startswith("@"):
        parts = line.split(None, 1)
        if len(parts) < 2 or not parts[1].strip():
            raise CronError("Missing command after macro schedule.")
        return parts[0], parts[1].strip()
    parts = line.split(None, 5)
    if len(parts) < 6 or not parts[5].strip():
        raise CronError("Expected 5 schedule fields followed by a command.")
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
    start_dt, tz = _resolve_start(start, tz)
    end_dt = start_dt + window
    jobs: list[CrontabJob] = []
    schedule_map: dict[datetime, list[CrontabJob]] = defaultdict(list)

    for line_no, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#") or _ENV_RE.match(line):
            continue

        try:
            schedule_str, command = _split_crontab_line(line)
        except CronError as exc:
            jobs.append(CrontabJob(line_no, line, "", "", error=str(exc)))
            continue

        if schedule_str.lower() == "@reboot":
            jobs.append(
                CrontabJob(line_no, line, schedule_str, command, explanation="At system startup", is_reboot=True)
            )
            continue

        try:
            expr = CronExpression.parse(schedule_str)
        except CronError as exc:
            jobs.append(CrontabJob(line_no, line, schedule_str, command, error=str(exc)))
            continue

        runs = expr.runs_between(start_dt, end_dt, tz=tz)
        next_run = runs[0] if runs else (expr.next_runs(count=1, start=start_dt, tz=tz) or [None])[0]
        job = CrontabJob(
            line_no, line, schedule_str, command,
            expression=expr, explanation=expr.explain(), next_run=next_run,
        )
        jobs.append(job)
        for ts in runs:
            schedule_map[ts].append(job)

    collisions = tuple(
        Collision(ts, tuple(colliding))
        for ts, colliding in sorted(schedule_map.items())
        if len(colliding) >= 2
    )
    return AuditReport(start_dt, end_dt, window, tz_name, tuple(jobs), collisions)
