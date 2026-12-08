# cronpeek

Zero-dependency Python CLI to explain cron expressions in plain English, preview upcoming runs across timezones, and audit crontab files for overlapping jobs.

```console
$ cronpeek explain "*/15 9-17 * * MON-FRI" --next 4 --tz America/New_York
Expression : */15 9-17 * * MON-FRI
Schedule   : Every 15 minutes, between 09:00 and 17:59, Monday through Friday
Timezone   : America/New_York

Next 4 run(s):
  1. 2026-06-01 09:00 EDT  (in 10m)
  2. 2026-06-01 09:15 EDT  (in 25m)
  3. 2026-06-01 09:30 EDT  (in 40m)
  4. 2026-06-01 09:45 EDT  (in 55m)
```

```console
$ cronpeek audit /etc/crontab --window 24h
Crontab audit: /etc/crontab  (window: 24h, timezone: UTC)
Jobs: 3 total, 3 valid, 0 invalid, 1 collision(s)

Jobs:
  [OK]  line 2: @daily  /usr/local/bin/db-backup.sh
        At 00:00  |  next: 2026-06-02 00:00 UTC
  [OK]  line 3: 0 0 * * *  /usr/local/bin/rotate-logs.sh
        At 00:00  |  next: 2026-06-02 00:00 UTC
  [OK]  line 4: 30 3 * * MON-FRI  /usr/local/bin/sync-reports.sh
        At 03:30, Monday through Friday  |  next: 2026-06-02 03:30 UTC

Collisions within 24h:
  ! 2026-06-02 00:00 UTC (2 jobs overlap):
      line 2: /usr/local/bin/db-backup.sh
      line 3: /usr/local/bin/rotate-logs.sh
```

## Install

Requires Python 3.10+ (stdlib only, zero runtime dependencies):

```console
pip install git+https://github.com/rfc1180/cronpeek.git
```

Or run directly from a checkout:

```console
PYTHONPATH=src python3 -m cronpeek explain "0 9 * * MON-FRI"
```

## Usage

### `cronpeek explain`

Explain any standard 5-field Vixie cron expression or macro (`@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`, `@yearly`, `@annually`). Supports ranges (`1-5`), steps (`*/15`, `1-10/2`), lists (`MON,WED,FRI`), month/weekday names (`JAN`–`DEC`, `SUN`–`SAT`), Vixie day-of-month/day-of-week OR semantics, leap years, and IANA timezones (including DST gap handling).

```console
cronpeek explain "<expr>" [--next N] [--tz TIMEZONE] [--from ISO_DATETIME] [--json]
```

| Flag | Default | Description |
| --- | --- | --- |
| `--next N` | `5` | Number of upcoming run timestamps to display |
| `--tz TIMEZONE` | `UTC` | IANA timezone name (e.g. `UTC`, `America/New_York`, `Europe/Berlin`) |
| `--from ISO_DATETIME` | now | Reference start timestamp in ISO-8601 format |
| `--json` | off | Emit structured JSON output |

### `cronpeek audit`

Parse a crontab file (or stdin with `-`), ignore comments and environment assignments, validate every schedule, and flag minutes where two or more jobs collide within the lookahead window.

```console
cronpeek audit <crontab-file|-> [--window DURATION] [--tz TIMEZONE] [--from ISO_DATETIME] [--json]
```

| Flag | Default | Description |
| --- | --- | --- |
| `--window DURATION` | `24h` | Lookahead window for overlap detection (`30m`, `24h`, `7d`, `1w`, `1d12h`) |
| `--tz TIMEZONE` | `UTC` | IANA timezone name |
| `--from ISO_DATETIME` | now | Reference start timestamp in ISO-8601 format |
| `--json` | off | Emit structured JSON output |

Pipe the current user's crontab directly:

```console
crontab -l | cronpeek audit - --window 7d
```

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success (valid expression, or clean crontab with no errors and no collisions) |
| `1` | Invalid cron expression, crontab syntax error, invalid timezone/window, or I/O error |
| `2` | Invalid CLI arguments |
| `3` | Crontab is syntactically valid, but one or more schedule collisions were detected |

## License

MIT
