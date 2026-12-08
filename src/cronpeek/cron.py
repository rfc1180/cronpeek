"""Core cron expression parser, scheduler, and plain-English explainer."""

from __future__ import annotations

import calendar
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

MONTH_NAMES: dict[str, int] = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

MONTH_LABELS: dict[int, str] = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}

DOW_NAMES: dict[str, int] = {
    "SUN": 0,
    "MON": 1,
    "TUE": 2,
    "WED": 3,
    "THU": 4,
    "FRI": 5,
    "SAT": 6,
}

DOW_LABELS: dict[int, str] = {
    0: "Sunday",
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
}


class CronError(ValueError):
    """Raised when a cron expression, timezone, or timestamp is invalid."""


def resolve_timezone(tz_name: str) -> ZoneInfo:
    """Resolve an IANA timezone name (or 'UTC') to a ZoneInfo object."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise CronError(f"Unknown timezone: {tz_name!r}") from exc
    except Exception as exc:
        raise CronError(f"Invalid timezone: {tz_name!r}") from exc


def parse_iso_datetime(value: str, tz: tzinfo) -> datetime:
    """Parse an ISO-8601 datetime string and attach/convert to `tz`.

    Supports trailing 'Z'/'z' on Python 3.10+.
    """
    raw = value.strip()
    if not raw:
        raise CronError("Empty datetime value.")
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CronError(f"Invalid ISO datetime: {value!r}") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def format_delta(delta: timedelta) -> str:
    """Format a positive timedelta as a concise human-readable relative delta."""
    total_seconds = int(delta.total_seconds())
    if total_seconds <= 0:
        return "now"

    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    years, days = divmod(days, 365)

    parts: list[str] = []
    if years:
        parts.append(f"{years}y")
    if days:
        parts.append(f"{days}d")
    if hours and len(parts) < 2:
        parts.append(f"{hours}h")
    if minutes and len(parts) < 2:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{seconds}s")
    return "in " + " ".join(parts)


@dataclass(frozen=True)
class CronField:
    """Parsed values and metadata for a single cron field."""

    raw: str
    values: frozenset[int]
    min_value: int
    max_value: int
    is_wildcard: bool

    @property
    def sorted_values(self) -> list[int]:
        return sorted(self.values)


def _parse_token_value(
    token: str,
    min_val: int,
    max_val: int,
    names: dict[str, int] | None,
    allow_seven_as_zero: bool,
    field_name: str,
) -> int:
    upper = token.upper()
    if names and upper in names:
        return names[upper]
    if not token.isdigit():
        raise CronError(f"Invalid {field_name} value: {token!r}")
    val = int(token)
    upper_bound = 7 if allow_seven_as_zero else max_val
    if val < min_val or val > upper_bound:
        raise CronError(
            f"{field_name} value {val} out of range ({min_val}-{upper_bound})"
        )
    return val


def _parse_field(
    raw: str,
    min_val: int,
    max_val: int,
    field_name: str,
    names: dict[str, int] | None = None,
    allow_seven_as_zero: bool = False,
) -> CronField:
    if not raw:
        raise CronError(f"Empty {field_name} field.")

    values: set[int] = set()
    is_wildcard = raw == "*"

    for part in raw.split(","):
        if not part:
            raise CronError(f"Empty list item in {field_name} field: {raw!r}")

        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2 or not pieces[1]:
                raise CronError(f"Invalid step syntax in {field_name} field: {part!r}")
            base, step_str = pieces
            if not step_str.isdigit():
                raise CronError(f"Invalid step value in {field_name} field: {step_str!r}")
            step = int(step_str)
            if step <= 0:
                raise CronError(f"Step must be >= 1 in {field_name} field: {part!r}")
        else:
            base = part
            step = 1

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0] or not bounds[1]:
                raise CronError(f"Invalid range in {field_name} field: {base!r}")
            start = _parse_token_value(
                bounds[0], min_val, max_val, names, allow_seven_as_zero, field_name
            )
            end = _parse_token_value(
                bounds[1], min_val, max_val, names, allow_seven_as_zero, field_name
            )
            # Support FRI-SUN (5-0 -> 5-7) and 5-7 for day-of-week.
            if allow_seven_as_zero and end == 0 and start > 0:
                end = 7
            if allow_seven_as_zero and start == 7:
                start = 0
            if start > end:
                raise CronError(
                    f"Range start {start} exceeds end {end} in {field_name} field: {base!r}"
                )
        else:
            start = _parse_token_value(
                base, min_val, max_val, names, allow_seven_as_zero, field_name
            )
            if "/" in part:
                if allow_seven_as_zero and start == 7:
                    start = 0
                end = max_val
            else:
                if allow_seven_as_zero and start == 7:
                    start = 0
                end = start

        for v in range(start, end + 1, step):
            values.add(0 if (allow_seven_as_zero and v == 7) else v)

    if not values:
        raise CronError(f"No valid values in {field_name} field: {raw!r}")

    return CronField(
        raw=raw,
        values=frozenset(values),
        min_value=min_val,
        max_value=max_val,
        is_wildcard=is_wildcard,
    )


def _wall_time_exists(dt: datetime) -> bool:
    """Return True if the local wall-clock datetime exists (not in a DST gap)."""
    utc = dt.astimezone(timezone.utc)
    roundtrip = utc.astimezone(dt.tzinfo)
    return (
        roundtrip.year == dt.year
        and roundtrip.month == dt.month
        and roundtrip.day == dt.day
        and roundtrip.hour == dt.hour
        and roundtrip.minute == dt.minute
    )


def _format_list(items: list[str], conjunction: str = "and") -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} {conjunction} {items[1]}"
    return f"{', '.join(items[:-1])}, {conjunction} {items[-1]}"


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


def _describe_step(field: CronField) -> int | None:
    """Return step N if raw is '*/N', else None."""
    if field.raw.startswith("*/") and "," not in field.raw:
        step_str = field.raw[2:]
        if step_str.isdigit():
            return int(step_str)
    return None


def _describe_named_set(
    values: list[int],
    labels: dict[int, str],
    plural_all: str | None = None,
) -> str:
    runs = _contiguous_runs(values)
    parts: list[str] = []
    for start, end in runs:
        if start == end:
            parts.append(labels[start])
        elif end - start == 1:
            parts.append(labels[start])
            parts.append(labels[end])
        else:
            parts.append(f"{labels[start]} through {labels[end]}")
    if plural_all and len(values) == len(labels):
        return plural_all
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
            raise CronError(
                "@reboot runs once at system startup and has no recurring time schedule."
            )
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

        minute = _parse_field(fields[0], 0, 59, "minute")
        hour = _parse_field(fields[1], 0, 23, "hour")
        dom = _parse_field(fields[2], 1, 31, "day-of-month")
        month = _parse_field(fields[3], 1, 12, "month", names=MONTH_NAMES)
        dow = _parse_field(
            fields[4], 0, 6, "day-of-week", names=DOW_NAMES, allow_seven_as_zero=True
        )

        return cls(
            raw=cleaned,
            normalized=normalized,
            minute=minute,
            hour=hour,
            day_of_month=dom,
            month=month,
            day_of_week=dow,
        )

    def _day_matches(self, year: int, month: int, day: int) -> bool:
        dom_match = day in self.day_of_month.values
        # Python weekday(): Mon=0..Sun=6; cron dow: Sun=0, Mon=1..Sat=6
        cron_dow = (calendar.weekday(year, month, day) + 1) % 7
        dow_match = cron_dow in self.day_of_week.values

        if not self.day_of_month.is_wildcard and not self.day_of_week.is_wildcard:
            # Standard Vixie cron semantics: when both DOM and DOW are restricted,
            # a date matches if EITHER condition matches.
            return dom_match or dow_match
        return dom_match and dow_match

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

        if tz is None:
            tz = start.tzinfo if (start and start.tzinfo is not None) else timezone.utc

        if start is None:
            base = datetime.now(tz)
        elif start.tzinfo is None:
            base = start.replace(tzinfo=tz)
        else:
            base = start.astimezone(tz)

        # Start strictly after `base` on a whole-minute boundary.
        cursor = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
        year_limit = cursor.year + max_years

        sorted_months = self.month.sorted_values
        sorted_hours = self.hour.sorted_values
        sorted_minutes = self.minute.sorted_values

        results: list[datetime] = []
        year = cursor.year
        month = cursor.month
        day = cursor.day
        hour = cursor.hour
        minute = cursor.minute

        while len(results) < count and year <= year_limit:
            # 1. Advance month if needed
            if month not in self.month.values:
                next_months = [m for m in sorted_months if m > month]
                if next_months:
                    month = next_months[0]
                    day, hour, minute = 1, sorted_hours[0], sorted_minutes[0]
                else:
                    year += 1
                    month = sorted_months[0]
                    day, hour, minute = 1, sorted_hours[0], sorted_minutes[0]
                continue

            # 2. Advance day if needed
            days_in_month = calendar.monthrange(year, month)[1]
            if day > days_in_month or not self._day_matches(year, month, day):
                found_day = False
                for d in range(day + 1, days_in_month + 1):
                    if self._day_matches(year, month, d):
                        day = d
                        hour, minute = sorted_hours[0], sorted_minutes[0]
                        found_day = True
                        break
                if not found_day:
                    if month == 12:
                        year += 1
                        month = 1
                    else:
                        month += 1
                    day, hour, minute = 1, sorted_hours[0], sorted_minutes[0]
                continue

            # 3. Advance hour if needed
            if hour not in self.hour.values:
                next_hours = [h for h in sorted_hours if h > hour]
                if next_hours:
                    hour = next_hours[0]
                    minute = sorted_minutes[0]
                else:
                    day += 1
                    hour, minute = sorted_hours[0], sorted_minutes[0]
                continue

            # 4. Advance minute if needed
            if minute not in self.minute.values:
                next_minutes = [m for m in sorted_minutes if m > minute]
                if next_minutes:
                    minute = next_minutes[0]
                else:
                    hour += 1
                    minute = sorted_minutes[0]
                continue

            candidate = datetime(year, month, day, hour, minute, tzinfo=tz)
            if _wall_time_exists(candidate):
                results.append(candidate)

            # Advance by 1 minute for the next iteration
            minute += 1
            if minute > 59:
                minute = 0
                hour += 1
                if hour > 23:
                    hour = 0
                    day += 1

        return results

    def runs_between(
        self,
        start: datetime,
        end: datetime,
        tz: tzinfo | None = None,
    ) -> list[datetime]:
        """Return all scheduled runs in the half-open interval (start, end]."""
        if tz is None:
            tz = start.tzinfo if start.tzinfo is not None else timezone.utc

        start_dt = start.astimezone(tz) if start.tzinfo else start.replace(tzinfo=tz)
        end_dt = end.astimezone(tz) if end.tzinfo else end.replace(tzinfo=tz)
        if end_dt <= start_dt:
            return []

        results: list[datetime] = []
        cursor = start_dt
        # Generate in batches to avoid unbounded work on huge windows.
        while True:
            batch = self.next_runs(count=64, start=cursor, tz=tz)
            if not batch:
                break
            reached_end = False
            for ts in batch:
                if ts > end_dt:
                    reached_end = True
                    break
                results.append(ts)
            if reached_end:
                break
            cursor = batch[-1]
        return results

    def explain(self) -> str:
        """Return a clear plain-English description of this cron expression."""
        parts: list[str] = []

        min_vals = self.minute.sorted_values
        hour_vals = self.hour.sorted_values
        min_step = _describe_step(self.minute)
        hour_step = _describe_step(self.hour)

        # Time-of-day clause
        if self.minute.is_wildcard and self.hour.is_wildcard:
            parts.append("Every minute")
        elif min_step and self.hour.is_wildcard:
            unit = "minute" if min_step == 1 else f"{min_step} minutes"
            parts.append(f"Every {unit}")
        elif len(min_vals) == 1 and len(hour_vals) == 1:
            parts.append(f"At {hour_vals[0]:02d}:{min_vals[0]:02d}")
        elif len(min_vals) == 1 and self.hour.is_wildcard:
            if min_vals[0] == 0:
                parts.append("Every hour, on the hour")
            else:
                parts.append(f"At minute {min_vals[0]} past every hour")
        elif len(min_vals) == 1 and hour_step:
            unit = "hour" if hour_step == 1 else f"{hour_step} hours"
            if min_vals[0] == 0:
                parts.append(f"Every {unit}")
            else:
                parts.append(f"At minute {min_vals[0]}, every {unit}")
        else:
            # Minute part
            if self.minute.is_wildcard:
                parts.append("Every minute")
            elif min_step:
                parts.append(f"Every {min_step} minutes")
            else:
                min_runs = _contiguous_runs(min_vals)
                min_strs = [
                    f"{a}-{b}" if a != b else str(a) for a, b in min_runs
                ]
                prefix = "At minute" if len(min_vals) == 1 else "At minutes"
                parts.append(f"{prefix} {_format_list(min_strs)}")

            # Hour part
            if not self.hour.is_wildcard:
                if hour_step:
                    parts.append(f"every {hour_step} hours")
                else:
                    hour_runs = _contiguous_runs(hour_vals)
                    if len(hour_runs) == 1 and hour_runs[0][0] != hour_runs[0][1]:
                        a, b = hour_runs[0]
                        parts.append(f"between {a:02d}:00 and {b:02d}:59")
                    else:
                        hour_strs = [
                            f"{a:02d}:00-{b:02d}:59" if a != b else f"{a:02d}:00"
                            for a, b in hour_runs
                        ]
                        parts.append(f"during {_format_list(hour_strs)}")

        # Day-of-month and Day-of-week clauses
        dom_clause: str | None = None
        if not self.day_of_month.is_wildcard:
            dom_step = _describe_step(self.day_of_month)
            if dom_step:
                dom_clause = f"every {dom_step} days"
            else:
                dom_runs = _contiguous_runs(self.day_of_month.sorted_values)
                dom_strs = [f"{a}-{b}" if a != b else str(a) for a, b in dom_runs]
                label = "day" if len(self.day_of_month.values) == 1 else "days"
                dom_clause = f"on {label} {_format_list(dom_strs)} of the month"

        dow_clause: str | None = None
        if not self.day_of_week.is_wildcard:
            dow_vals = self.day_of_week.sorted_values
            if dow_vals == [1, 2, 3, 4, 5]:
                dow_clause = "Monday through Friday"
            elif dow_vals == [0, 6]:
                dow_clause = "on weekends (Saturday and Sunday)"
            else:
                dow_desc = _describe_named_set(dow_vals, DOW_LABELS)
                dow_clause = f"on {dow_desc}"

        if dom_clause and dow_clause:
            parts.append(f"{dom_clause} or {dow_clause}")
        elif dom_clause:
            parts.append(dom_clause)
        elif dow_clause:
            parts.append(dow_clause)

        # Month clause
        if not self.month.is_wildcard:
            month_step = _describe_step(self.month)
            if month_step:
                parts.append(f"every {month_step} months")
            else:
                month_desc = _describe_named_set(self.month.sorted_values, MONTH_LABELS)
                parts.append(f"in {month_desc}")

        return ", ".join(parts)
