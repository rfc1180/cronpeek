"""Module entrypoint for `python -m cronpeek`."""

from __future__ import annotations

import sys

from cronpeek.cli import main

if __name__ == "__main__":
    sys.exit(main())
