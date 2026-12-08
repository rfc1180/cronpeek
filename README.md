# cronpeek

Zero-dependency Python CLI to explain cron expressions in plain English, preview upcoming runs across timezones, and detect crontab overlaps.

```console
$ cronpeek "*/15 9-17 * * MON-FRI" --next 4 --tz America/New_York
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

Requires Python 3.10+ (stdlib only):

```console
pip install git+https://github.com/rfc1180/cronpeek.git
```

## Usage

Supports 5-field Vixie cron expressions (ranges, steps, lists, `JAN`–`DEC`, `SUN`–`SAT`, DOM/DOW OR semantics, leap years, DST gaps) and macros (`@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`, `@yearly`, `@annually`).

```console
cronpeek "<expr>" [--next N] [--tz TIMEZONE] [--from ISO_DATETIME] [--json]
cronpeek explain "<expr>" [options]
cronpeek audit <file|-> [--window DURATION] [--tz TIMEZONE] [--from ISO_DATETIME] [--json]
crontab -l | cronpeek audit - --window 7d
```

| Flag | Default | Description |
| --- | --- | --- |
| `--next N` | `5` | Upcoming runs to display (`explain` / shorthand) |
| `--window DURATION` | `24h` | Overlap lookahead window (`30m`, `24h`, `7d`, `1w`, `1d12h`) |
| `--tz TIMEZONE` | `UTC` | IANA timezone name (e.g. `America/New_York`, `Europe/Berlin`) |
| `--from ISO_DATETIME` | now | Reference ISO-8601 start timestamp |
| `--json` | off | Emit structured JSON output |

**Exit codes:** `0` ok · `1` invalid expression/crontab/I/O error · `2` invalid CLI args · `3` valid crontab with collisions.

## License

MIT
