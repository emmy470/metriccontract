<p align="center">
  <img src="https://raw.githubusercontent.com/emmy470/metriccontract/main/assets/logo.png" width="112" alt="metriccontract logo">
</p>

# metriccontract

**English** | [简体中文](README.zh-CN.md)

**Unit tests for your metric definitions.**

Scan warehouse SQL and extract aggregates, deduplication, filters, joins, grouping, row selection in subqueries, and windows into a semantic fingerprint. After the SQL changes, compare it with the baseline to identify exactly which part of a metric's definition changed during PR review, and block the change with stable exit codes.

[![CI](https://github.com/emmy470/metriccontract/actions/workflows/ci.yml/badge.svg)](https://github.com/emmy470/metriccontract/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/metriccontract.svg)](https://pypi.org/project/metriccontract/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

> Metric drift is one of the most insidious data-warehouse bugs: nothing crashes, but two teams stop agreeing on the numbers.
> `metriccontract` turns metric definitions into versionable fingerprints. A semantic diff shows exactly what changed, and CI blocks it in the PR.

---

## 30-second Quickstart

```bash
pipx install metriccontract

# The repository includes a synthetic example: 3 tables and 4 metrics.
metriccontract check --config examples/demo-warehouse/metriccontract.yaml
```

```text
metriccontract — 指标口径检查
通过 4 · 漂移 0 · 新增 0 · 缺失 0 · 错误 0；变更 breaking=0 warn=0 info=0
OK: 未发现口径漂移
```

The CLI currently uses Chinese labels for human-readable output. Exit codes and machine-readable formats are stable.

Apply the intentional drift included in the example:

```bash
cp examples/demo-warehouse/drift/ads_gmv_daily.sql \
   examples/demo-warehouse/sql/ads_gmv_daily.sql
metriccontract check --config examples/demo-warehouse/metriccontract.yaml
```

```text
通过 3 · 漂移 1 · 新增 0 · 缺失 0 · 错误 0；变更 breaking=3 warn=0 info=0

| 指标 | 字段 | 等级 | 变更前 | 变更后 |
|---|---|---|---|---|
| gmv_daily | time_grain | BREAKING | day | week |
| gmv_daily | filters | BREAKING | pay_status = 'PAID' | pay_status IN ('PAID','SHIPPED') |
| gmv_daily | extras.query.group_by | BREAKING | pay_date | DATE_TRUNC('WEEK', pay_date) |
```

The exit code is `1`.

On Windows, run the local demo with:

```powershell
powershell -ExecutionPolicy Bypass -File examples/demo-warehouse/run-demo.ps1
```

---

## What problem does it solve?

### 1. One `WHERE` change and tomorrow's dashboard no longer matches

**Before**: `pay_status = 'PAID'` becomes `pay_status IN ('PAID','SHIPPED')`. CI stays green, and code review misses the business impact.

**After**: `metriccontract` classifies the change to the `filters` set as `breaking`, highlights it in the PR comment, and lists the added condition.

### 2. A calendar month silently becomes a rolling 30 days

**Before**: `GROUP BY month` becomes `dt >= date_sub(current_date, 30)`. Nothing errors. The mismatch only surfaces when YoY numbers are compared in a weekly meeting.

**After**: Changes to `time_grain` / `time_column` are classified as `breaking`, and the rolling window is recorded in the fingerprint.

### 3. Reviewing large volumes of meaningless SQL formatting diffs every day

**Before**: Renaming aliases, adding whitespace, or reordering `IN` values creates noise in text diffs.

**After**: Case, whitespace, table aliases, `IN` order, `AND`/`OR` order, and numeric literal forms are normalized. Semantically equivalent changes produce no diff.

---

## Installation

### Users

```bash
pipx install metriccontract
# or
uv tool install metriccontract

# For the latest development version:
pipx install "git+https://github.com/emmy470/metriccontract.git"
```

### Standalone desktop app (no Python required)

Download the application for your architecture from the [v1.1.0 release](https://github.com/emmy470/metriccontract/releases/tag/v1.1.0):

| Platform | Download | Usage |
|---|---|---|
| Windows x64 | [GUI (`.exe`)](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-windows-x86_64-gui.exe) | Opens without a console window |
| Windows x64 | [CLI (`.exe`)](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-windows-x86_64.exe) | Runs in PowerShell/CMD; suitable for scripts and CI |
| Linux x86_64 | [GUI (`.tar.gz`)](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-linux-x86_64-gui.tar.gz) | A single executable after extraction; requires a graphical session |
| macOS arm64 (Apple Silicon) | [GUI (`.tar.gz`)](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-macos-arm64-gui.tar.gz) | Extract and open `metriccontract.app`; requires a graphical session |
| macOS x86_64 (Intel) | [GUI (`.tar.gz`)](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-macos-x86_64-gui.tar.gz) | Extract and open `metriccontract.app`; requires a graphical session |

Before running, download the [SHA-256 manifest](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/SHA256SUMS.txt) from the release page. Windows and macOS binaries are unsigned, and macOS builds are not notarized. If SmartScreen or Gatekeeper reports an unknown publisher or developer, verify the file hash before running it.

```powershell
Get-FileHash -Path .\metriccontract-1.1.0-windows-x86_64*.exe -Algorithm SHA256
.\metriccontract-1.1.0-windows-x86_64.exe --version
.\metriccontract-1.1.0-windows-x86_64.exe check --config metriccontract.yaml
```

Linux requires a graphical session, glibc, and system graphics libraries. If Chinese fonts are missing, install `fonts-noto-cjk`. After downloading the archive and manifest into the same directory, run:

```bash
sha256sum -c --ignore-missing SHA256SUMS.txt
tar -xzf metriccontract-1.1.0-linux-x86_64-gui.tar.gz
./metriccontract-1.1.0-linux-x86_64-gui
```

To launch it from the application menu, save the following as `~/.local/share/applications/metriccontract.desktop`. Set `Exec` to the absolute path of the extracted executable; `Terminal=false` prevents a terminal window from opening.

```ini
[Desktop Entry]
Type=Application
Name=MetricContract
Exec=/home/yourname/.local/bin/metriccontract-1.1.0-linux-x86_64-gui
Terminal=false
Categories=Development;
```

macOS requires a graphical session. After downloading the archive for your Mac's architecture (`arm64` for Apple Silicon, `x86_64` for Intel) and the manifest into the same directory, compare the archive hash with the matching entry in `SHA256SUMS.txt`, then extract and open the app (the example uses `arm64`):

```bash
shasum -a 256 metriccontract-1.1.0-macos-arm64-gui.tar.gz
tar -xzf metriccontract-1.1.0-macos-arm64-gui.tar.gz
open metriccontract.app
```

If Gatekeeper blocks the unsigned app, right-click `metriccontract.app` and choose **Open**, or remove the quarantine attribute:

```bash
xattr -dr com.apple.quarantine metriccontract.app
```

The standalone desktop application supports `--config`, repeatable `--path`, and `--check-runtime`. If the GUI fails to start, Windows displays an error dialog. Diagnostic logs are written to `%LOCALAPPDATA%\metriccontract\startup-error.log` on Windows and to `$XDG_STATE_HOME/metriccontract/startup-error.log` (default `~/.local/state/metriccontract/startup-error.log`) on Linux and macOS.

For release verification, `--self-test` runs the bundled desktop workflow (default contract generation, drift detail, preview writeback with local backup, and HTML export) through real Tk widgets without opening file dialogs.

### Building the standalone desktop app locally

Build natively on the target operating system using the matching architecture (Windows/Linux: x86_64; macOS: arm64 or x86_64), Python 3.11+, and working Tkinter. Ubuntu 22.04 ships Python 3.10 by default; provide a newer interpreter instead of replacing the system Python. For Linux, build on the oldest Ubuntu/glibc version in your support range and use a Tk build with Xft/Fontconfig (for example, `libtk8.6` on Ubuntu) so Chinese fonts render correctly.

```bash
python -m pip install -e ".[exe]"
python scripts/build-desktop.py
```

Executables or archives (`metriccontract.app` for macOS) and per-platform SHA-256 manifests are written to `dist/desktop/` by default. Existing files with the same names are not overwritten; use `--output-dir` to choose a new directory.

### Developing from source

```bash
git clone https://github.com/emmy470/metriccontract.git
cd metriccontract
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"
```

Tests can also be run from the project root without installing the package:

```bash
PYTHONPATH=src python -m unittest discover -s tests -t .
```

---

## Core commands

| Command | Purpose | Typical use |
|---|---|---|
| `metriccontract init` | Scan SQL and generate candidate contracts and baselines | Initial onboarding |
| `metriccontract check` | Compare current SQL with the contract baseline | PR gate / local verification |
| `metriccontract accept` | Write current fingerprints back to the baseline after review | Intentional definition changes |
| `metriccontract diff` | Compare two fingerprint YAML/JSON files | Cross-branch or cross-environment comparison |
| `metriccontract report` | Generate Markdown, standalone HTML, JUnit XML, or SARIF reports | Weekly reports, audits, CI artifacts |
| `metriccontract gui` | Launch single-window visual inspection and baseline confirmation | Import SQL locally and inspect field-level diffs |

### `init`

```bash
metriccontract init \
  --path warehouse/sql \
  --dialect hive \
  --out metriccontract.yaml \
  --timezone Asia/Shanghai \
  --currency CNY
```

`init` produces **candidates** only. Metric names come from SQL aliases and are derived automatically when no alias exists. After generation, manually confirm the name, description, owner, and `source`. Existing output files are rejected by default; use `--force` to overwrite explicitly.

If any SQL file fails to scan, `init` returns `2` and does not create or overwrite the contract. Neither `--force` nor `--dry-run` bypasses scan errors.

Use `--dialect tsql`, `mysql`, `postgres`, or `oracle` for SQL Server, MySQL, PostgreSQL, or Oracle. `check`, `accept`, and the GitHub Action read `defaults.dialect` from the contract; one contract maps to one dialect.

### `check`

```bash
metriccontract check \
  --config metriccontract.yaml \
  --format markdown \
  --fail-on warn
```

Output formats: `text` / `json` / `markdown` / `junit` / `sarif`. The same formats work with `diff`.

Check only SQL affected by the current Git changes:

```bash
# Working tree changes relative to HEAD
metriccontract check --changed

# CI / PR: compare with the target branch
metriccontract check --changed --base-ref origin/main

# From the repository root, limit the demo to SQL changes under sql/
metriccontract check --config examples/demo-warehouse/metriccontract.yaml \
  --changed --path "examples/demo-warehouse/sql/**/*.sql"
```

`--changed` compares the working tree with `HEAD` by default. Use `--base-ref` together with `--changed` to select a different base. The check includes untracked SQL files and reports metrics from deleted sources as `missing`. When a valid scope has zero SQL changes, `check` and `report` return `0` with an informational message.

`--path` accepts a SQL file, directory, or quoted glob relative to the working directory. Metrics outside the selected scope are marked `unscanned`. After moving an implementation file, confirm and update its `source` so the check uses the intended file even when another file defines the same metric.

In v1.0.1, `check`, `report` and `accept` validate the scope before filtering Git changes. The path or glob must match an existing SQL file or a SQL file deleted in the Git diff. An invalid scope returns `2` even with `--fail-on never`. Both `accept --dry-run` and `accept` stop before updating the baseline.

Exit codes:

| Exit code | Meaning |
|---|---|
| `0` | No warn/breaking drift (subject to `--fail-on`) |
| `1` | Drift at or above the threshold |
| `2` | Contract, YAML, SQL parsing, or configuration error, or metrics in scope cannot be uniquely resolved |

### `accept`

After manually reviewing SQL changes, write the current semantic fingerprints back to the contract baseline:

```bash
# Preview first; do not write files
metriccontract accept \
  --config metriccontract.yaml \
  --reason "Reviewed and approved payment-status scope change" \
  --dry-run

# Accept only metrics affected by the current change and matching gmv_*
metriccontract accept --changed --metric "gmv_*" \
  --reason "Reviewed and approved GMV amount field change"
```

Safety behavior:

- Only metrics already registered in the contract are updated. New metrics found in SQL are not added automatically.
- Missing or out-of-scope metrics keep their existing baseline and are never deleted.
- Writeback is refused if any scanned file has a parse error or a selected same-named metric cannot be matched uniquely.
- Writeback uses a temporary file in the same directory followed by an atomic replace, avoiding a half-written YAML file.
- The entire contract is rewritten in canonical form, so review the diff before committing. `reason` must state the business justification.

Recommended flow: run `check` and inspect the drift, manually confirm the SQL change, run `accept --reason ...`, run `check` again, then commit the PR.

### `diff`

```bash
metriccontract diff \
  --base examples/fingerprints/gmv_base.yaml \
  --head examples/fingerprints/gmv_head.yaml
```

### `report`

```bash
metriccontract report \
  --config metriccontract.yaml \
  --format html \
  --out reports
```

This generates a single-file `reports/metriccontract-report.html` with inline CSS and no CDN or network dependency. The top of the report includes status cards, pass rate, metric-status distribution, and a visualization of field-change severities.

#### CI reports (v1.1.0)

```bash
metriccontract report --config examples/demo-warehouse/metriccontract.yaml --format junit --out reports
metriccontract report --config examples/demo-warehouse/metriccontract.yaml --format sarif --out reports
```

These commands write `reports/metriccontract-report.xml` and `reports/metriccontract-report.sarif` in UTF-8. For stdout, use `check --format junit` or `diff --format sarif`. Both commands support either format.

JUnit marks drift and missing implementations as failures, indeterminate results as errors, and new or unscanned metrics as skipped. SARIF 2.1.0 lists findings only; a clean check has no alerts. It includes a SQL statement start or parser line only when known. `--fail-on` controls the exit code, not the reported findings. Reports can contain SQL expressions and filter values; review them before sharing. [Status mapping and output contract](docs/public-interface.md#8-junit-xml-与-sarif-210v110)

### `gui`

If you do not want to remember CLI flags, start the local single-window interface:

```bash
metriccontract gui --config metriccontract.yaml
```

You can also pre-import one or more SQL files or directories at startup:

```bash
metriccontract gui \
  --config metriccontract.yaml \
  --path warehouse/sql/ads_gmv_daily.sql \
  --path warehouse/sql/dwd
```

The interface supports:

- Selecting a contract file.
- When no contract exists, choosing a dialect for a new contract after importing SQL, then clicking "Generate default contract..." or running a check and confirming generation. Existing contracts are checked according to their `defaults.dialect`, independent of the dropdown.
- Importing multiple SQL files or directories. Without imports, the contract's `sql_paths` / `source` entries are used. With imports, only selected paths are scanned, and metrics outside that scope are shown as "Unchecked".
- Viewing each metric as passing, drifted, new, missing, unchecked, or indeterminate.
- Seeing status counts, pass rate for resolved items, and field-change severities in the top health overview.
- Dragging the splitter to resize the metric table and detail panes. Selecting a changed field shows complete before/after values side by side without truncating long expressions.
- Running scans in the background while the window remains responsive. Rescanning, exporting stale results, and writeback are disabled during a scan. A new scan clears the previous results, and diagnostics at the bottom show the file, available line number, and reason.
- Entering a change reason and confirming writeback to the baseline. Writeback is limited to drift or missing-baseline items for registered metrics; new metrics found in SQL are never registered automatically.
- Exporting a standalone HTML report.
- Rechecking with F5 or Ctrl+Enter.

#### Scope management, filtering, and safe writeback

- Select imported items and click "Remove selected" or press Delete. Removal changes only the scan scope and does not delete local files. The interface shows "Check full contract" or "Check imported items only" and counts deduplicated SQL files using the actual scope and exclusion rules. Switching contracts or imports marks previous results as "Needs recheck"; writeback and export are disabled until the check is rerun.
- Search by metric name or SQL source path, optionally combined with status and highest change severity. Filtering affects only the table, not overview counts or the default HTML report scope. You can copy the current metric's sources or all field differences without truncation.
- Select acceptable metrics, enter a reason, and click "Preview and write back...". The preview shows before/after values and audit information for every field to be written. After confirmation, the application rechecks the SQL file list, file contents, and original contract in the scan scope, and refuses writeback if anything changed or matching is ambiguous.
- Writeback first creates `.metriccontract-<original-name>.<random>.bak` next to the contract, then atomically replaces the contract. Backup failure or cancellation leaves the contract unchanged. Only selected metrics are updated; YAML layout and comments may change, while the backup preserves the original bytes. To restore, save the current contract elsewhere, copy the backup shown by the interface back to the original contract path, and recheck. Do not edit the contract or SQL in another application during writeback. The backup contains the original contract and must not be committed to Git or uploaded.

Check the Tkinter environment before startup:

```bash
metriccontract gui --check-runtime
```

The GUI still parses local SQL only: it does not connect to a database, execute SQL, or upload SQL or data. The Python installation requires local Tkinter; the standalone app bundles Python and Tcl/Tk, while Linux still requires a graphical session.

---

## Contract file

The default filename is `metriccontract.yaml`. See [docs/contract-schema.md](docs/contract-schema.md) for the schema.

```yaml
version: 1
defaults:
  dialect: hive
  timezone: Asia/Shanghai
  currency: CNY

sql_paths:
  - "dwd/**/*.sql"
  - "ads/**/*.sql"

exclude:
  paths:
    - "legacy/**"
  metrics:
    - "debug_*"

metrics:
  - name: gmv_daily
    description: "Paid order amount (excluding refunds)"
    source: "ads/ads_gmv_daily.sql"
    owner: "@data-team"
    baseline:
      fingerprint:
        aggregate: sum
        expression: "SUM(paid_amount)"
        filters:
          - "pay_status = 'PAID'"
          - "dt >= '2020-01-01'"
        time_grain: day
        time_column: pay_date
        distinct_keys: []
        joins: []
        currency: CNY
        timezone: Asia/Shanghai
      recorded_at: "2026-12-01"
      reason: "Initial baseline"
    severity:
      filters: breaking
      time_grain: breaking
      expression: warn

fail_on: warn
```

`exclude.paths` supports directory prefixes and globs relative to the directory containing the contract; `exclude.metrics` supports metric-name globs. Matching is case-insensitive. Excluded metrics are not evaluated for drift, new, or missing status, and `accept` does not write them. Report summaries show the excluded count.

### Fingerprint fields

| Field | Meaning |
|---|---|
| `model` | Primary table |
| `aggregate` | `sum` / `count` / `count_distinct` / `avg` / `min` / `max` / `ratio` / `mixed` |
| `expression` | Normalized aggregate expression |
| `filters` | Set of `WHERE` conditions plus `HAVING` conditions |
| `time_grain` | `day` / `week` / `month` / `year` / `rolling_30d` / `none` |
| `time_column` | Time column |
| `distinct_keys` | Deduplication keys |
| `joins` | Tables and conditions involved in joins |
| `currency` / `timezone` | Unit and reporting timezone |
| `extras` | Extended semantics such as `window.1.partition_by`, `window.1.order_by`, `window.1.frame`, and `rolling_window` |

### Change rules

| Change | Default severity |
|---|---|
| `filters` added or removed | `breaking` |
| `time_grain` / `time_column` | `breaking` |
| `currency` / `timezone` | `breaking` |
| `expression` / `aggregate` | `warn` |
| `distinct_keys` / `joins` / `model` | `warn` |
| `extras` | `info` |
| Whitespace, case, aliases, `IN` order, and similar noise only | No diff |

Each metric can override the defaults with `severity:`. For example, a legacy metric may temporarily allow `filters: warn`, but production definitions should remain `breaking`.

---

## GitHub Action

The repository provides a composite Action; see [action/action.yml](action/action.yml).

```yaml
name: metriccontract

on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  metric-contract:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: emmy470/metriccontract/action@v1.1.0
        with:
          config: metriccontract.yaml
          comment: true
          fail_on: breaking
```

To check only SQL changed in the PR, fetch the full history and pass the base SHA:

```yaml
steps:
  - uses: actions/checkout@v4
    with:
      fetch-depth: 0
  - uses: emmy470/metriccontract/action@v1.1.0
    with:
      changed: true
      base_ref: ${{ github.event.pull_request.base.sha }}
```

The Action will:

1. Run `metriccontract check --format markdown`.
2. Write the report to the Step Summary and the console.
3. Update the same PR comment using a hidden marker instead of stacking a new comment on every push.
4. Return the check status according to `fail_on`.

See [docs/github-action.md](docs/github-action.md) for details.

---

## Dogfooding

This repository uses `metriccontract` to check `examples/demo-warehouse`:

```bash
metriccontract check --config examples/demo-warehouse/metriccontract.yaml
metriccontract report \
  --config examples/demo-warehouse/metriccontract.yaml \
  --format html --out examples/demo-warehouse/reports
```

The example contains:

- 3 synthetic tables: `demo_orders`, `demo_order_items`, and `demo_regions`
- 4 metrics: GMV, paid order count, refund rate, and AOV
- 1 intentional drift: expanded payment-status scope and day grain changed to week grain
- Synthetic data only, with no enterprise database names, customer names, or connection strings

---

## How it differs from alternatives

| Alternative | Strengths | What it does not cover |
|---|---|---|
| dbt Semantic Layer / MetricFlow | Semantic-layer modeling and metric compilation | Requires dbt; does not directly check whether two Hive/Doris raw SQL implementations agree |
| DataHub / OpenLineage | Table-level lineage and platform governance | Requires deployment and a service stack; not a semantic diff of metric definitions |
| SQL linters such as sqlfluff | Syntax, style, and conventions | Do not understand the business semantics of aggregates, filters, and time windows |
| Manual review | Flexible | Slow, error-prone, untraceable, and has no stable exit codes |
| `metriccontract` | Raw SQL metric fingerprints + semantic diff + PR gate | The current version does not connect to databases, build lineage graphs, or apply automatic fixes |

---

## FAQ

**Q1: Does it execute my SQL?**

No. It parses the AST and normalizes strings only. It does not connect to a database or execute SQL.

**Q2: Does it upload SQL or data?**

No. The core path is fully local. The Action posts only the generated Markdown report to the current PR comment.

**Q3: Which dialects are supported?**

The current version accepts `hive`, `doris`, `presto`, `clickhouse`, `spark`, `trino`, SQL Server (`tsql`), `mysql`, PostgreSQL (`postgres`), and `oracle`. Oracle support includes regular SQL and static `SELECT ... INTO` statements written directly in simple anonymous blocks and stored procedures; dynamic SQL and procedural control flow are not analyzed. See [dialect notes](docs/dialect-notes.md).

**Q4: What should I do when SQL parsing fails?**

`check` reports the file and available line number and returns exit code `2`. First verify the selected dialect. For unsupported procedural scripts, export the metric query to a separate `.sql` file instead of forcing it through another dialect.

**Q5: Why doesn't `init` modify my SQL directly?**

Metric identification is semi-automatic. `init` generates candidates only; names, descriptions, owners, and severities require human confirmation so the tool does not define business semantics for you.

**Q6: Will alias, whitespace, or case changes be reported?**

Pure formatting changes are not reported. Case inside string literals, whitespace inside strings, leading zeros, and parentheses that affect operator precedence are preserved. If an older baseline lost those semantics, the first recheck may show differences. Use `metriccontract check` to inspect field differences against the original baseline SQL, then use `metriccontract accept --dry-run` to confirm the proposed metrics; do not bulk-accept.

**Q7: Can I check only one metric?**

Yes. Keep only that metric in the contract, or use `--path` to point at the SQL file that contains it.

**Q8: How do I accept an intentional definition change?**

First confirm that the SQL change is required by the business, then run `metriccontract accept --reason "why it changed"`. Preview with `--dry-run` and narrow the scope with `--metric` / `--changed` when useful. The command rewrites only metrics already present in the contract, does not delete missing metrics, and does not register new metrics automatically. Review the YAML diff before committing.

**Q9: How is this different from dbt tests?**

dbt tests validate data quality; `metriccontract` verifies whether the metric definition itself changed. They are complementary.

**Q10: Why are there three exit codes instead of only 0/1?**

`2` specifically means a configuration or parsing error, preventing CI from mistaking "the tool did not run correctly" for "the metric definition drifted".

---

## Roadmap

- **v0.2.0**: Done. Hardened semantic correctness (CTEs/subqueries, window functions, rolling windows).
- **v0.2.1**: Done. Automatic baseline acceptance, exclusion rules, and changed-files-only checks.
- **v0.3.0**: Done. Standalone visualization, file imports, visual diffs, and confirmed baseline updates.
- **v0.4.0**: Done. Default contracts, health-overview visualization, logo, and single-file icon.
- **v0.4.1**: Done. Fixed false missing reports and baseline matching for metrics with the same name.
- **v0.5.0**: Hardened metric judgments, background scanning with side-by-side diffs, and standalone Windows / Linux desktop apps.
- **v0.6.0**: Import-scope management, search and filtering, full diff copying, and preview/backup before baseline writeback.
- **v0.7.0**: SQL Server, MySQL, PostgreSQL, Oracle, and partial PL/SQL support; selectable dialect when generating a desktop contract.
- **v0.7.1**: Fixed CTE tracking and some date-grain detection for CREATE TABLE, CREATE VIEW, and INSERT queries; scan errors now block contract generation or overwrite.
- **v0.8.0**: Detect drift in regular grouping, same-named columns across tables, subquery deduplication and row limiting, and named windows; support field-by-field read-only migration previews.
- **v0.9.1**: Maintenance release hardening error handling and input validation without changing the public v1 interfaces.
- **v0.9.0**: Stable-boundary release. Freezes CLI exit codes, JSON v1, Markdown/HTML structure, Action inputs/outputs, and contract v1; aligns full field values and diagnostics across CLI / GUI / HTML, verifies legacy v0.7.1 / v0.8.0 contracts, and completes release verification.
- **v1.0.0-rc.1**: Release candidate for the formal 1.0 gates. Adds outer-join order, repeated-join, top-level `DISTINCT`, and `QUALIFY` drift detection; reports cross-file unregistered same-alias metrics; extends the 10-dialect regression matrix; and verifies legacy v0.7.1–v0.9.x contracts and packaged desktop workflows.
- **v1.0.0**: First stable release, promoted from v1.0.0-rc.1 after the formal release-gate verification.
- **v1.0.1**: Distinguish invalid scan paths from unchanged SQL, track deleted sources in globs, and reject blank filters before updating baselines.
- **v1.1.0**: Optional JUnit XML and SARIF 2.1.0 reports without changes to existing output formats or exit codes.
- **Next**: GitLab CI / pre-commit, accuracy and performance improvements. CSV/Parquet result comparison will be evaluated separately.

---

## License / Contributing / Documentation

- License: [Apache-2.0](LICENSE)
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- Dialect notes: [docs/dialect-notes.md](docs/dialect-notes.md)
- Contract schema: [docs/contract-schema.md](docs/contract-schema.md)
- Public interface: [docs/public-interface.md](docs/public-interface.md)
- Action documentation: [docs/github-action.md](docs/github-action.md)

## Author and acknowledgements

- **Author**: GitHub: https://github.com/emmy470 | Gitee: https://gitee.com/KingSleyF
