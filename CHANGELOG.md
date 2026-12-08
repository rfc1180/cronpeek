# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-09

### Added
- `--format {text,json,md}` option for both `explain` and `audit`, including Markdown schedule table export (`--format md`) for docs and runbooks.
- `--utc` shortcut flag as an alias for `--tz UTC`.
- Interactive TTY ANSI styling with strict [`NO_COLOR`](https://no-color.org/) and `TERM=dumb` support.
- Direct shorthand `cronpeek "<expr>"` invocation without requiring the `explain` subcommand.
- Realistic sample crontab in `examples/sample.crontab` with intentional collisions for immediate testing.
- `CHANGELOG.md`, `CONTRIBUTING.md`, and GitHub issue templates.

### Changed
- Consolidated core cron parsing, explanation, scheduling, and auditing modules into `cronpeek.cron`.
- Kept `--json` as a backwards-compatible alias for `--format json`.

## [0.1.0] - 2026-12-08

### Added
- Initial zero-dependency Python 3.10+ CLI (`cronpeek explain` and `cronpeek audit`).
- 5-field Vixie cron parser with macros (`@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`, `@yearly`, `@annually`, `@reboot`), DOM/DOW OR semantics, leap years, and IANA timezone / DST handling.
- Crontab validation and lookahead overlap detection with JSON output and CI-friendly exit codes.
