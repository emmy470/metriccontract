"""PyInstaller entry point for the standalone ``metriccontract`` executable."""

from __future__ import annotations

from metriccontract.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
