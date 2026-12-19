# Changelog

All notable changes to this project are documented in this file.

## [0.9.1] - 2026-12-18

### Fixed

- Return exit code `2` with a readable message instead of a traceback when
  `report`, `init`, or `accept` cannot write the output file.
- Reject duplicate metric names in `diff` input documents instead of silently
  overwriting earlier metrics.
- Preserve JSON formatting when `accept`, `init`, or the desktop app writes a
  `.json` contract back to disk.
- Scan explicitly supplied external SQL files even when their paths contain
  default ignored directory names such as `build` or `dist`, and accept
  case-insensitive `.sql` extensions during directory scans.
- Reject fractional, `NaN`, and `Infinity` rolling-window expressions instead
  of truncating them to the wrong integer window.
- Keep large and high-precision numeric literals stable in normalization
  without raising `InvalidOperation` or merging distinct constants.
- Normalize unexpected Action exit codes and pre-report crashes to `2` so the
  public `exit-code` output stays within `0` / `1` / `2`.
- Report a user-facing error when `--changed` cannot execute `git`.

## [0.9.0] - 2026-12-18

### Changed

- Freeze the public v1 boundaries for CLI exit codes, JSON reports, Markdown/HTML
  output structure, Action inputs/outputs, and `metriccontract.yaml` contracts.
  Documented in [docs/public-interface.md](docs/public-interface.md) and covered
  by snapshot and exit-code tests.
- Align CLI, GUI, Markdown, HTML, and JSON on the six metric statuses, Chinese
  status labels, upper-case change severity labels, full field values, scan
  diagnostics, excluded metrics, and incomplete-check notices. Markdown now
  includes the complete metric status table, and HTML always shows all six
  status cards.
- Show unverified metrics (`error` / `unscanned`) and checked totals in the
  desktop health summary and diagnostics panel. Dashboard error counts now
  include both metric errors and error-level scan issues.

### Fixed

- Keep full field values in reports: renderers no longer shorten field values
  at 100 characters, matching the desktop detail view.
- Prevent a missing or empty report from crashing the PR comment step, paginate
  existing-comment discovery, and keep HTTP permission failures non-fatal so
  comment errors never override the check exit code.
- Make the Action emit a readable failure report and Step Summary when the CLI
  fails before producing Markdown, and always enforce the captured `0` / `1` /
  `2` check result even if the comment step fails.

### Verified

- Added Action self-tests and unit coverage for pass, breaking drift, parse
  error (exit `2` even with `fail_on: never`), `warn` threshold behavior,
  incremental `changed` + `base_ref`, missing `base_ref`, unscanned metrics,
  CLI failure fallback reports, comment update deduplication, and read-only
  comment tokens.
- Added synthetic contracts produced by v0.7.1 and v0.8.0 wheels to verify
  readability, read-only preview, backup/restore, and refusal to write ambiguous
  matches. No SQL dialect or major feature was added in this release.

## [0.8.0] - 2026-12-11

- Preview pending baseline updates by field with `accept --dry-run --format json`.
  The preview includes SQL source locations and never writes the contract.
- Detect additions, removals and changes to ordinary `GROUP BY` keys as breaking drift.
- Detect changes to the source table of identically named measure columns, including
  self-join roles and resolvable CTE and derived-table projections. Renaming a table alias
  without changing its binding no longer causes drift in new baselines.
- Keep v1 contracts readable without rewriting them. Missing grouping or column-source
  fingerprints are reported as unknown (`warn`); unresolved column bindings or unsupported
  grouping forms fail closed with exit code `2`.
- Detect downstream impact from changes to `SELECT DISTINCT`, row limits, offsets, and row
  selection order in CTEs and derived tables, including supported `TOP` and `FETCH` forms.
- Resolve named window definitions within their SELECT scopes. Detect changes in the effective
  partition, order, or frame; equivalent aliases and inline windows compare cleanly. Undefined,
  cyclic, or conflicting references fail closed. Older fingerprints require read-only review
  before the newly captured window or source-row semantics can be verified.

## [0.7.1] - 2026-12-11

### Fixed

- Follow metric sources through CTEs in view/table creation and insert queries.
  Skip unrelated non-metric CTEs; reject unsupported set operations on the
  metric's source path or at the top level of an aggregate query.
- Recognize day and month buckets in Hive, and recognize native date truncation
  in Doris, Presto, Spark, and Trino.
- Refuse to create or replace a contract on scan errors in every dialect, even
  with `init --force` or `init --dry-run`.
- Write redirected `check` and `diff` reports as UTF-8 on Windows.

The YAML schema is unchanged. Unchanged SQL can produce new drift when older
fingerprints did not include the corrected fields. Review these differences
against the original baseline SQL before accepting them. Unsupported set
operations can now return exit code `2` instead of producing a partial result.

## [0.7.0] - 2026-12-10

### Added

- Add SQL Server, MySQL, PostgreSQL, and Oracle dialects, including static
  `SELECT ... INTO` extraction in simple Oracle PL/SQL blocks and procedures.
- Choose the SQL dialect when generating a contract in the desktop app.
  The new dialects preserve native expressions, date buckets, and row limits.

## [0.6.0] - 2026-12-09

### Added

- Remove selected SQL imports, see the file count for the active scope, and
  mark previous results as stale when the contract or imports change.
- Find metrics by name or SQL source; filter by status and highest change
  severity, and copy complete field differences. Dashboard totals and the
  default HTML export still cover the entire check.
- Review the exact baseline field values before applying selected updates.
  The desktop app rechecks input contents and writes a byte-for-byte local
  backup before atomically replacing the contract. CLI `accept` is unchanged.

## [0.5.0] - 2026-12-09

### Added

- Build separate Windows windowed and Linux x86_64 standalone GUI executables
  on their native hosts, with checksum manifests and readable startup diagnostics.
  The Windows console executable remains available.

### Changed

- Organize the desktop workspace around import scope, check status, and a
  resizable result and detail split. Field values are shown side by side in full.
- Run scans and baseline actions off the Tk event loop. A new check clears old
  results, blocks conflicting actions, and leaves file and line diagnostics.

### Fixed

- Preserve semantic parentheses, literal whitespace, and numeric strings in
  SQL fingerprints while ignoring redundant conjunction parentheses.
- Match same-name definitions by exact fingerprint and unambiguous source/model
  evidence, never by SQL order. Ambiguous definitions cannot update a baseline.
- Distinguish confirmed missing metrics, unscanned imports, and unverifiable SQL
  in GUI, CLI, and HTML. A declared source is not replaced by a same-name metric
  from another file. Partial checks report `unscanned`; ambiguity is an error (2).
- Cover these distinctions with 59 expected metric outcomes across 50 synthetic cases.

The YAML schema is unchanged. Review any newly visible differences in legacy
fingerprints against the original baseline SQL before accepting them; information
discarded by older normalization cannot be recovered from the YAML alone.

## [0.4.1] - 2026-12-08

### Fixed

- Match numbered contract entries to the original SQL alias, so definitions
  that share an alias in one file are checked independently.
- Pair checks and baseline updates with the same SQL definition. Matching
  fingerprints are paired first to preserve the association after reordering.
- Preserve candidates with distinct fingerprints even when their aliases,
  expressions, and filters match.

Existing generated contracts can be reused when the original entries and their
generation metadata are intact. New contracts record the original `sql_alias`
for numbered entries.

## [0.4.0] - 2026-12-08

### Added

- Add one-click default contract generation in the desktop app. A standalone
  user can import SQL files or directories, confirm a suggested
  `metriccontract.yaml` path, and immediately run checks without preparing a
  contract by hand.
- Add a visual health dashboard to the desktop app: status cards, a stacked
  metric-status bar, severity bars, pass rate, and drift/missing counts.
- Add visual summary cards, status distribution, metric status table, and
  severity bars to the standalone HTML report.
- Add the `metriccontract` vector/raster mark, README logo, desktop window
  icon, and multi-size Windows `.ico` for the single-file executable.

### Changed

- Extend contract initialization to accept multiple SQL files and directories
  in one operation.
- The GUI contract row now exposes `生成默认契约…`; running a check with a
  missing contract and imported SQL offers to generate one automatically.
- PyInstaller bundles the packaged logo asset and embeds the Windows icon.

### Tests

- 258 tests pass, including real Tkinter dashboard/default-contract coverage;
  total coverage remains above the enforced 86% threshold.
- `ruff check .`, `ruff format --check .`, and `mypy src` pass.

### Upgrade

- No fingerprint format or severity-rule change. Existing 0.3.x baselines
  remain valid.

### Artifacts

- PyPI package `metriccontract 0.4.0`.
- Windows x86_64 single-file executable attached to the v0.4.0 GitHub Release.

## [0.3.0] - 2026-12-08

### Added

- Add `metriccontract gui`, a local Tkinter desktop visualizer for selecting a
  contract, importing one or more SQL files/directories, inspecting field-level
  diffs, and confirming reviewed baseline updates.
- Add `--check-runtime` for verifying the Tkinter runtime, plus repeatable
  `--path` inputs for preloading SQL files or directories.
- Allow `check_contract` and `accept_baselines` to scan multiple imported
  paths in one run.
- Add a headless GUI controller and UI smoke test covering drift rendering,
  baseline confirmation, repeated checks, and standalone HTML export.

### Changed

- GUI baseline writes require a non-empty reason and only allow registered
  metrics that have drift or a missing baseline; unregistered SQL metrics are
  never auto-added.
- GUI imports show missing registered metrics when the imported paths do not
  cover their SQL, matching explicit path override semantics.
- Re-running a check in the same window now clears previous result and diff
  rows before repopulating the trees.
- CI runs the Tkinter UI test under Xvfb, so the desktop layer participates in
  the coverage gate.
- The PyInstaller spec explicitly includes `metriccontract.gui`.

### Tests

- 253 tests pass, including the real Tkinter UI smoke test; total coverage is
  88% with the enforced 86% threshold.
- `ruff check .`, `ruff format --check .`, and `mypy src` pass.

### Upgrade

- No fingerprint format or severity-rule change. Existing baselines remain
  valid.

### Artifacts

- PyPI package `metriccontract 0.3.0`.
- Windows x86_64 single-file executable attached to the v0.3.0 GitHub Release.

## [0.2.1] - 2026-12-07

### Added

- Add `metriccontract accept` to write reviewed SQL fingerprints back to
  existing contract metrics, with `--metric`, `--changed`, `--reason`, and
  `--dry-run` controls.
- Add `exclude.paths` and `exclude.metrics` contract rules. Excluded metrics do
  not participate in drift, new-metric, or missing-metric decisions.
- Add `--changed` incremental checks to `check`, `report`, and `accept`.
  `--base-ref` compares against a specific Git ref and deleted SQL files still
  produce missing-metric results.
- Add `changed` and `base_ref` inputs to the composite GitHub Action. Incremental
  mode fails explicitly when `base_ref` is missing instead of silently scanning
  zero files.

### Changed

- Contract updates now use an atomic temporary-file replacement.
- `accept` refuses to write when any scanned SQL file has a parse error, never
  deletes missing baselines, and never auto-registers metrics absent from the
  contract.
- Extend report summaries and JSON output with excluded-metric counts.

### Tests

- 242 tests pass; total coverage is 89% with an enforced 86% threshold.

### Upgrade

- No fingerprint format change. Existing 0.2.0 baselines remain valid.

### Artifacts

- PyPI package `metriccontract 0.2.1`.
- Windows x86_64 single-file executable attached to the v0.2.1 GitHub Release.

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
