# Changelog

All notable changes to this project are documented in this file.

## [0.1.0] - 2026-12-06

### Added

- `init` scans Hive/Doris/Presto/ClickHouse SQL and writes candidate baselines.
- `check` compares current SQL fingerprints against `metriccontract.yaml`.
- Semantic normalization for aliases, whitespace, case, IN/AND/OR order,
  numeric literals, date literals, and table qualifiers.
- Field-level diff severity: `info`, `warn`, `breaking`.
- `diff` for two YAML/JSON fingerprint documents.
- `report` writes Markdown or standalone HTML.
- Composite GitHub Action with stable PR comment update.
- Synthetic `examples/demo-warehouse` with 3 tables, 4 metrics, and 1 deliberate
  drift.
- 170 unit/integration tests using the standard library test runner and pytest;
  CLI subprocesses are included in coverage (86% total, threshold 85%).
- Published to PyPI as `metriccontract 0.1.0`.
- Windows x86_64 single-file executable built with PyInstaller, attached to the
  GitHub Release; no Python installation required.

### Security

- No database connection, no SQL execution, and no network request in the core
  check path.
- Examples contain synthetic data only.
