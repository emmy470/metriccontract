# Changelog

All notable changes to this project are documented in this file.

## [0.2.0] - 2026-12-07

### Changed

- Propagate CTE and FROM-subquery filters, joins, and source-table identity into
  outer aggregate fingerprints; unsupported UNION sources fail explicitly
  instead of silently dropping semantics.
- Replace raw window AST text with stable, indexed partition/order/frame fields.
- Detect normalized rolling-window forms such as
  `DATE_ADD(CURRENT_DATE, 30 * -1)` and `CURRENT_DATE - INTERVAL 12 MONTH`.
- Reject unsupported rolling-window units instead of treating year/week
  intervals as one-day lookbacks.
- Constrain `sqlglot` to the tested 30.x series.
- Window and CTE/subquery fingerprints can change after the semantic fixes;
  refresh those baselines when upgrading from 0.1.0.

### Tests

- Add regressions for multi-level CTE filters, CTE-derived time grains,
  subquery lookbacks, window frames, multiple windows, interval units, and
  UNION failure.
- 209 tests pass; total coverage is 88% with an enforced 86% threshold.

### Artifacts

- PyPI package `metriccontract 0.2.0`.
- Windows x86_64 single-file executable attached to the v0.2.0 GitHub Release.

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
