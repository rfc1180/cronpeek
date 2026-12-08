# Contributing to cronpeek

Thank you for your interest in contributing to `cronpeek`!

## Guiding Principles

- **Zero runtime dependencies:** `cronpeek` relies strictly on the Python 3.10+ standard library. Please do not introduce third-party runtime dependencies.
- **Small, focused changes:** Keep pull requests scoped to a single bug fix or feature with clear commit messages.
- **Tests required:** Every bug fix or new feature should include unit and/or CLI tests under `tests/`.

## Development Setup

```console
git clone https://github.com/rfc1180/cronpeek.git
cd cronpeek
python3 -m pip install -e .
```

## Running Tests

Run the full test suite using Python's built-in `unittest` runner:

```console
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

You can also try the CLI directly against the included sample crontab:

```console
cronpeek audit examples/sample.crontab --window 24h
cronpeek audit examples/sample.crontab --window 24h --format md
```

## Reporting Issues

- For bugs, include the exact command, input expression or crontab snippet, expected behavior, actual output, and Python version.
- For feature requests, describe the workflow or problem you are trying to solve.

## Pull Request Checklist

- [ ] All tests pass (`PYTHONPATH=src python3 -m unittest discover -s tests -v`).
- [ ] No external runtime dependencies added.
- [ ] Documentation (`README.md`, `CHANGELOG.md`) updated when user-facing behavior changes.
