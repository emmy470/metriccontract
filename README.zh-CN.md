<p align="center">
  <img src="https://raw.githubusercontent.com/emmy470/metriccontract/main/assets/logo.png" width="112" alt="metriccontract logo">
</p>

# metriccontract

[English](README.md) | **简体中文**

**给数据指标口径写单元测试。**

扫描数仓 SQL，把聚合、去重、过滤、JOIN、分组、下层选行和窗口抽成语义指纹；改动 SQL 后与基线比对，在 PR 阶段指出「GMV 的哪条口径变了」，并用稳定退出码拦截。

[![CI](https://github.com/emmy470/metriccontract/actions/workflows/ci.yml/badge.svg)](https://github.com/emmy470/metriccontract/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/metriccontract.svg)](https://pypi.org/project/metriccontract/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

> 口径漂移是数仓里最难查的一类 bug：它不报错，只让两个部门对不上数。
> `metriccontract` 把指标口径抽成可版本化的指纹，用 diff 告诉你这次改动改变了哪个语义，并在 PR 上直接拦下来。

---

## 30 秒 Quickstart

```bash
pipx install metriccontract

# 仓库自带合成示例：3 张表、4 个指标
metriccontract check --config examples/demo-warehouse/metriccontract.yaml
```

```text
metriccontract — 指标口径检查
通过 4 · 漂移 0 · 新增 0 · 缺失 0 · 错误 0；变更 breaking=0 warn=0 info=0
OK: 未发现口径漂移
```

把示例中的故意漂移覆盖进去：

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

退出码为 `1`。

Windows 本地演示可用：

```powershell
powershell -ExecutionPolicy Bypass -File examples/demo-warehouse/run-demo.ps1
```

---

## 它解决什么问题

### 1. 改了一个 WHERE，第二天看板对不上数

**Before**：`pay_status = 'PAID'` 被改成 `pay_status IN ('PAID','SHIPPED')`，CI 全绿，代码 review 也没看出业务影响。

**After**：`metriccontract` 把 `filters` 集合变化判为 `breaking`，PR 评论直接标红并列出新增条件。

### 2. 自然月悄悄变成滚动 30 天

**Before**：`GROUP BY month` 改成 `dt >= date_sub(current_date, 30)`，没有报错，周会上才发现同比口径不可比。

**After**：`time_grain` / `time_column` 变化判为 `breaking`，同时把滚动窗口写入指纹。

### 3. 每天 review 大量无意义 SQL 格式 diff

**Before**：改别名、加空格、调整 `IN` 顺序，都会在文本 diff 里制造噪音。

**After**：大小写、空白、表别名、`IN` 顺序、`AND/OR` 顺序、数字字面量形式归一化；语义不变则不报差异。

---

## 安装

### 用户

```bash
pipx install metriccontract
# 或
uv tool install metriccontract

# 需要最新开发版本时：
pipx install "git+https://github.com/emmy470/metriccontract.git"
```

### 独立桌面版（免 Python）

从 [v1.1.0 发布页](https://github.com/emmy470/metriccontract/releases/tag/v1.1.0)下载对应架构的应用：

| 平台 | 下载 | 使用方式 |
|---|---|---|
| Windows x64 | [GUI（`.exe`）](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-windows-x86_64-gui.exe) | 打开时不弹出控制台 |
| Windows x64 | [CLI（`.exe`）](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-windows-x86_64.exe) | 在 PowerShell/CMD 中运行，适合脚本和 CI |
| Linux x86_64 | [GUI（`.tar.gz`）](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-linux-x86_64-gui.tar.gz) | 解包后为单文件，需图形会话 |
| macOS arm64（Apple Silicon） | [GUI（`.tar.gz`）](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-macos-arm64-gui.tar.gz) | 解包后打开 `metriccontract.app`，需图形会话 |
| macOS x86_64（Intel） | [GUI（`.tar.gz`）](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/metriccontract-1.1.0-macos-x86_64-gui.tar.gz) | 解包后打开 `metriccontract.app`，需图形会话 |

运行前请从发布页下载 [SHA256 校验清单](https://github.com/emmy470/metriccontract/releases/download/v1.1.0/SHA256SUMS.txt)。Windows 与 macOS 文件均未签名，macOS 构建也未经过公证；若 SmartScreen 或 Gatekeeper 提示未知发布者 / 开发者，请核对文件哈希再运行。

```powershell
Get-FileHash -Path .\metriccontract-1.1.0-windows-x86_64*.exe -Algorithm SHA256
.\metriccontract-1.1.0-windows-x86_64.exe --version
.\metriccontract-1.1.0-windows-x86_64.exe check --config metriccontract.yaml
```

Linux 需要图形会话、glibc 和系统图形库。中文字体缺失时可安装 `fonts-noto-cjk`。下载归档和清单后，在同一目录运行：

```bash
sha256sum -c --ignore-missing SHA256SUMS.txt
tar -xzf metriccontract-1.1.0-linux-x86_64-gui.tar.gz
./metriccontract-1.1.0-linux-x86_64-gui
```

如需在应用菜单中启动，可在 `~/.local/share/applications/metriccontract.desktop` 保存以下内容。`Exec` 要填实际可执行文件的绝对路径；`Terminal=false` 不打开终端。

```ini
[Desktop Entry]
Type=Application
Name=MetricContract
Exec=/home/yourname/.local/bin/metriccontract-1.1.0-linux-x86_64-gui
Terminal=false
Categories=Development;
```

macOS 需要图形会话。请按 Mac 架构（Apple Silicon 为 `arm64`，Intel 为 `x86_64`）下载对应归档和校验清单到同一目录，将归档的 SHA256 与 `SHA256SUMS.txt` 中对应条目核对一致后，再解包并打开应用（以下以 `arm64` 为例）：

```bash
shasum -a 256 metriccontract-1.1.0-macos-arm64-gui.tar.gz
tar -xzf metriccontract-1.1.0-macos-arm64-gui.tar.gz
open metriccontract.app
```

未签名的应用若被 Gatekeeper 拦截，可右键 `metriccontract.app` 选择“打开”，或移除隔离属性：

```bash
xattr -dr com.apple.quarantine metriccontract.app
```

独立桌面程序支持 `--config`、可重复的 `--path` 和 `--check-runtime`。图形启动失败时 Windows 会显示错误对话框；诊断日志位于 Windows 的 `%LOCALAPPDATA%\metriccontract\startup-error.log`，或 Linux / macOS 的 `$XDG_STATE_HOME/metriccontract/startup-error.log`（默认 `~/.local/state/metriccontract/startup-error.log`）。

发布验收时可用 `--self-test`：通过真实 Tk 组件自动走通默认契约生成、漂移详情、预览写回与本地备份、HTML 导出，不弹出文件选择对话框。

### 本地构建独立桌面版

在目标系统上按对应架构原生构建（Windows/Linux 为 x86_64；macOS 为 arm64 或 x86_64），需要 Python 3.11+ 和可用的 Tkinter；Ubuntu 22.04 自带 Python 3.10，请另备较新解释器，不替换系统 Python。Linux 建议在目标范围内最老的 Ubuntu/glibc 上构建，并使用启用 Xft/Fontconfig 的 Tk（如 Ubuntu 的 `libtk8.6`），避免中文字体无法正确显示。

```bash
python -m pip install -e ".[exe]"
python scripts/build-desktop.py
```

可执行文件或归档（macOS 为 `metriccontract.app`）和分平台 SHA256 清单默认保存在 `dist/desktop/`。已有同名文件时不会覆盖；可用 `--output-dir` 指定新目录。

### 从源码开发

```bash
git clone https://github.com/emmy470/metriccontract.git
cd metriccontract
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"
```

不安装也可以在项目根目录运行测试：

```bash
PYTHONPATH=src python -m unittest discover -s tests -t .
```

---

## 核心命令

| 命令 | 用途 | 典型场景 |
|---|---|---|
| `metriccontract init` | 扫描 SQL，生成候选契约与基线 | 首次接入 |
| `metriccontract check` | 当前 SQL 对比契约基线 | PR 门禁 / 本地自查 |
| `metriccontract accept` | 复核后把当前指纹写回基线 | 有意口径变更 |
| `metriccontract diff` | 对比两份指纹 YAML/JSON | 跨分支、跨环境比较 |
| `metriccontract report` | 生成 Markdown、独立 HTML、JUnit XML 或 SARIF 报告 | 周报、审计、CI 产物 |
| `metriccontract gui` | 启动单窗口可视化检查与基线确认 | 本地导入 SQL、查看字段级 diff |

### `init`

```bash
metriccontract init \
  --path warehouse/sql \
  --dialect hive \
  --out metriccontract.yaml \
  --timezone Asia/Shanghai \
  --currency CNY
```

`init` 只产出**候选**：指标名来自 SQL 别名，没有别名时自动派生；生成后应人工确认名称、描述、owner 与 `source`。已有输出文件时默认拒绝覆盖，可用 `--force` 显式覆盖。

任一 SQL 扫描出错时，`init` 返回 `2`，不创建或覆盖契约。`--force` 和 `--dry-run` 均不能跳过扫描错误。

SQL Server、MySQL、PostgreSQL、Oracle 分别使用 `--dialect tsql`、`mysql`、`postgres`、`oracle`。`check`、`accept` 和 GitHub Action 会读取契约中的 `defaults.dialect`；一个契约对应一种方言。

### `check`

```bash
metriccontract check \
  --config metriccontract.yaml \
  --format markdown \
  --fail-on warn
```

输出格式：`text` / `json` / `markdown` / `junit` / `sarif`。`diff` 同样支持这五种格式。

只检查本次 Git 变更涉及的 SQL：

```bash
# 工作区相对 HEAD 的改动
metriccontract check --changed

# CI / PR：与目标分支比较
metriccontract check --changed --base-ref origin/main

# 在仓库根目录运行，只检查示例 sql/ 目录下变更的 SQL
metriccontract check --config examples/demo-warehouse/metriccontract.yaml \
  --changed --path "examples/demo-warehouse/sql/**/*.sql"
```

`--changed` 默认比较工作区与 `HEAD`。指定其他比较基准时，`--base-ref` 须与 `--changed` 一起使用。检查包含未跟踪的 SQL 文件，已删除来源对应的指标会报告为 `missing`。有效范围内没有 SQL 变更时，`check` 和 `report` 返回 `0` 并说明原因。

`--path` 支持 SQL 文件、目录或带引号的 glob，相对路径以当前工作目录为准。范围外的指标标记为 `unscanned`（未检查）。移动 SQL 文件后请核对并更新 `source`，确保同名指标按指定来源匹配。

v1.0.1 中，`check`、`report` 和 `accept` 在筛选 Git 变更前先校验检查范围。路径拼错或 glob 既未匹配现有 SQL 也未匹配 Git 记录的删除项时，即使指定 `--fail-on never` 也返回 `2`。`accept` 的预览和实际写回都会终止，原契约保留。

退出码：

| 退出码 | 含义 |
|---|---|
| `0` | 无 warn/breaking 漂移（取决于 `--fail-on`） |
| `1` | 存在达到阈值的漂移 |
| `2` | 契约、YAML、SQL 解析或配置错误，或扫描范围内存在无法唯一判定的指标 |

### `accept`

人工复核 SQL 变更后，把当前语义指纹写回契约基线：

```bash
# 先预览，不写文件
metriccontract accept \
  --config metriccontract.yaml \
  --reason "已复核支付状态口径调整" \
  --dry-run

# 只接受本次变更涉及、且匹配 gmv_* 的指标
metriccontract accept --changed --metric "gmv_*" \
  --reason "已复核 GMV 金额字段调整"
```

安全行为：

- 只更新契约中已登记的指标；SQL 里出现但契约未登记的新指标不会被自动加入。
- 指标缺失或不在检查范围时保留原基线，不删除指标。
- 任一扫描文件存在解析错误，或选中的同名指标无法唯一匹配时，拒绝写回。
- 写回使用同目录临时文件 + 原子替换，避免中途失败留下半个 YAML。
- 会按规范格式重写整个契约，提交前应检查 diff；`reason` 必须写明业务原因。

推荐流程是 `check` 看到漂移 → 人工确认 SQL 变更 → `accept --reason ...` → 再跑一次 `check` → 提交 PR。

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

生成单文件 `reports/metriccontract-report.html`，内联 CSS，无 CDN、无网络依赖。
报告顶部包含状态卡片、通过率、指标状态分布和字段变更等级可视化。

#### CI 报告（v1.1.0）

```bash
metriccontract report --config examples/demo-warehouse/metriccontract.yaml --format junit --out reports
metriccontract report --config examples/demo-warehouse/metriccontract.yaml --format sarif --out reports
```

两条命令分别生成 UTF-8 编码的 `reports/metriccontract-report.xml` 和 `reports/metriccontract-report.sarif`。需要直接读取标准输出时，可用 `check --format junit` 或 `diff --format sarif`，两条命令均支持这两种格式。

JUnit 把漂移和缺失标为失败，无法判定标为错误，新增和未检查标为跳过。SARIF 2.1.0 不为通过项生成告警，只在有依据时标注 SQL 语句起始行或解析器报错行。`--fail-on` 只控制退出码，不会隐藏报告中的问题。报告可能包含 SQL 表达式与过滤条件值，分享前请核对。[状态映射与输出约定](docs/public-interface.md#8-junit-xml-与-sarif-210v110)

### `gui`

不需要记命令行参数时，可以启动本地单窗口界面：

```bash
metriccontract gui --config metriccontract.yaml
```

也可以在启动时预导入一个或多个 SQL 文件、目录：

```bash
metriccontract gui \
  --config metriccontract.yaml \
  --path warehouse/sql/ads_gmv_daily.sql \
  --path warehouse/sql/dwd
```

界面支持：

- 选择契约文件；
- 没有契约文件时，导入 SQL 后先选「新契约方言」，再点击「生成默认契约…」或运行检查并确认生成；已有契约按其 `defaults.dialect` 检查，不受下拉框影响；
- 多选导入 SQL 文件或目录；未导入时使用契约中的 `sql_paths` / `source`，导入后只扫描所选路径，未覆盖的指标显示为「未检查」；
- 按指标查看通过、漂移、新增、缺失、未检查或无法判定；
- 顶部健康概览显示状态计数、已判定项通过率和字段变更等级；
- 拖动分隔线调整指标表与详情的宽度；选中变更字段后并排查看完整的基线与当前值，不截断长表达式；
- 扫描在后台运行，期间仍可调整窗口，不能重复扫描、导出旧结果或写回；重查会清空上次结果，底部诊断显示文件、可用行号和原因；
- 填写变更原因后确认写回基线；只允许写回已登记指标的漂移或缺 baseline 项，不会自动登记 SQL 中出现的新指标；
- 导出独立 HTML 报告；
- 使用 F5 或 Ctrl+Enter 重新检查。

#### 范围管理、筛选与安全写回

- 选中导入项后点击「移除选中」或按 Delete；移除只改变扫描范围，不删除本地文件。界面显示「按完整契约检查」或「仅检查导入项」，并按实际范围与排除规则统计去重后的 SQL 文件数。切换契约或导入项后，上次结果标为「需重查」；重新检查前不能写回或导出。
- 输入指标名或 SQL 来源路径的片段，可组合状态和最高变更等级。筛选只影响表格，不改变概览计数或默认 HTML 报告范围。可以复制当前指标的来源或全部字段差异，复制内容不截断。
- 选中可接受的指标、填写原因，再点「预览并写回…」。预览显示此次写入的各字段前后值和审计信息。确认后复核本次扫描范围内的 SQL 文件清单、文件内容和契约原文；发现变动或匹配有歧义则拒绝写回。
- 写回时先在契约同目录生成 `.metriccontract-<原文件名>.<随机名>.bak`，再原子替换原契约。备份失败或取消不会修改契约。只更新选中指标的数据，YAML 排版和注释可能变化；备份保留原始字节。需恢复时，先另存当前契约，再把界面提示的备份复制回原契约路径，并重新检查。写回期间请勿在其他应用同时编辑契约或 SQL；备份包含原契约内容，请勿提交到 Git 或上传。

启动前可检查 Tkinter 环境：

```bash
metriccontract gui --check-runtime
```

GUI 仍然只解析本地 SQL，不连数据库、不执行 SQL、不上传 SQL 或数据。Python 安装版需要本机 Tkinter；独立桌面版已内置 Python 和 Tcl/Tk，Linux 仍需图形会话。

---

## 契约文件

默认文件名 `metriccontract.yaml`，schema 见 [docs/contract-schema.md](docs/contract-schema.md)。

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
    description: "已支付订单金额（不含退款）"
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
      reason: "首次登记基线"
    severity:
      filters: breaking
      time_grain: breaking
      expression: warn

fail_on: warn
```

`exclude.paths` 支持目录前缀和 glob，按契约文件所在目录解析；`exclude.metrics` 支持指标名 glob。匹配大小写不敏感。被排除的指标不参与漂移、新增、缺失判定，也不会被 `accept` 写回；报告摘要会显示排除数量。

### 指纹字段

| 字段 | 含义 |
|---|---|
| `model` | 主表 |
| `aggregate` | `sum` / `count` / `count_distinct` / `avg` / `min` / `max` / `ratio` / `mixed` |
| `expression` | 归一化聚合表达式 |
| `filters` | `WHERE` 条件集合 + `HAVING` 条件集合 |
| `time_grain` | `day` / `week` / `month` / `year` / `rolling_30d` / `none` |
| `time_column` | 时间列 |
| `distinct_keys` | 去重键 |
| `joins` | 参与 join 的表与条件 |
| `currency` / `timezone` | 单位与统计时区 |
| `extras` | 扩展语义，如 `window.1.partition_by`、`window.1.order_by`、`window.1.frame`、`rolling_window` |

### 判定规则

| 变化 | 默认等级 |
|---|---|
| `filters` 增删 | `breaking` |
| `time_grain` / `time_column` | `breaking` |
| `currency` / `timezone` | `breaking` |
| `expression` / `aggregate` | `warn` |
| `distinct_keys` / `joins` / `model` | `warn` |
| `extras` | `info` |
| 仅空白、大小写、别名、`IN` 顺序等噪音 | 无差异 |

每个指标可用 `severity:` 覆盖默认等级。例如历史指标暂时允许 `filters: warn`，但建议正式口径保持 `breaking`。

---

## GitHub Action

仓库内提供 composite Action，源码见 [action/action.yml](action/action.yml)。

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

只检查 PR 变更 SQL 时，必须获取完整历史并传入 base SHA：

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

Action 会：

1. 运行 `metriccontract check --format markdown`；
2. 写 Step Summary / 控制台报告；
3. 用隐藏 marker 更新同一条 PR 评论，避免每次 push 堆评论；
4. 按 `fail_on` 返回检查状态。

详细说明见 [docs/github-action.md](docs/github-action.md)。

---

## Dogfooding

本仓库自身用 `metriccontract` 检查 `examples/demo-warehouse`：

```bash
metriccontract check --config examples/demo-warehouse/metriccontract.yaml
metriccontract report \
  --config examples/demo-warehouse/metriccontract.yaml \
  --format html --out examples/demo-warehouse/reports
```

示例仓包含：

- 3 张合成表：`demo_orders`、`demo_order_items`、`demo_regions`
- 4 个指标：GMV、支付订单数、退款率、AOV
- 1 个故意漂移：支付状态范围扩大 + 日粒度改为周粒度
- 全部数据为合成数据，不含任何企业库名、客户名或连接串

---

## 与替代方案的差异

| 方案 | 强项 | 不覆盖的部分 |
|---|---|---|
| dbt Semantic Layer / MetricFlow | 语义层建模、指标编译 | 需要 dbt；不直接覆盖 Hive/Doris 原始 SQL 的「两份实现是否一致」 |
| DataHub / OpenLineage | 表级血缘、平台治理 | 需要部署与服务栈；不是「口径语义 diff」 |
| sqlfluff 等 SQL lint | 语法、风格、规范 | 不理解聚合、过滤条件、时间窗口的业务语义 |
| 人工 review | 灵活 | 慢、漏、不可追溯、无稳定退出码 |
| `metriccontract` | 原始 SQL 口径指纹 + 语义 diff + PR 门禁 | 当前版本不连库、不做血缘图、不做自动修复 |

---

## FAQ

**Q1：会执行我的 SQL 吗？**

不会。只解析 AST 和做字符串归一化，不连数据库、不执行 SQL。

**Q2：会上传 SQL 或数据吗？**

不会。核心路径完全本地；Action 只把生成的 Markdown 报告发到当前 PR 评论。

**Q3：支持哪些方言？**

当前版本接受 `hive`、`doris`、`presto`、`clickhouse`、`spark`、`trino`，以及 SQL Server（`tsql`）、`mysql`、PostgreSQL（`postgres`）、`oracle`。Oracle 支持普通 SQL，以及简单匿名块和存储过程中直接写出的静态 `SELECT ... INTO`；不分析动态 SQL 或过程控制流。详见 [方言说明](docs/dialect-notes.md)。

**Q4：SQL 解析失败怎么办？**

`check` 会报告文件和可用行号，返回退出码 `2`。请先核对所选方言；如遇不支持的过程脚本，请将指标查询单独导出为 `.sql`，不要换用其他方言强行解析。

**Q5：为什么 `init` 不直接改我的 SQL？**

口径识别是半自动的。`init` 只生成候选，名称、描述、owner、严重等级需要人确认，避免工具替你定义业务。

**Q6：别名、空格、大小写变化会报错吗？**

纯格式变化不会。字符串里的大小写、空格、前导零与影响运算优先级的括号会保留。若旧基线已丢失这些语义，首次复检可能出现差异；先用 `metriccontract check` 查看字段差异并对照原基准 SQL，再用 `metriccontract accept --dry-run` 确认拟更新的指标，不要批量接受。

**Q7：可以只检查一个指标吗？**

可以。在契约中只保留该 metric，或用 `--path` 指向包含它的 SQL 文件。

**Q8：怎么接受一次有意的口径变更？**

先确认 SQL 变更是业务需要的，再运行 `metriccontract accept --reason "变更原因"`。建议先用 `--dry-run` 预览，并可配合 `--metric` / `--changed` 缩小范围。命令只改写契约中已有指标，不删除缺失指标，不自动登记新指标；提交前仍需 review YAML diff。

**Q9：和 dbt tests 有什么区别？**

dbt tests 验证数据质量；`metriccontract` 验证「指标定义本身是否被改动」。两者互补。

**Q10：为什么退出码不是 0/1 二值？**

`2` 专门表示配置/解析错误，避免 CI 把「工具没跑起来」误判成「口径漂移」。

---

## Roadmap

- **v0.2.0**：已完成，语义正确性加固（CTE/子查询、窗口函数、滚动窗口）。
- **v0.2.1**：已完成，基线自动接受、排除规则、仅检查变更文件。
- **v0.3.0**：已完成，单程序可视化、文件导入、可视化 diff 与确认更新基线。
- **v0.4.0**：已完成，默认契约、健康概览可视化、LOGO 与单文件图标。
- **v0.4.1**：已完成，修复同名指标误报缺失及基线匹配。
- **v0.5.0**：指标判定准确性加固、后台扫描与并排差异、Windows / Linux 独立桌面版。
- **v0.6.0**：导入范围管理、搜索筛选与完整差异复制、预览并备份后写回基线。
- **v0.7.0**：支持 SQL Server、MySQL、PostgreSQL、Oracle 和部分 PL/SQL；桌面版可选方言生成契约。
- **v0.7.1**：修复建表、建视图、写表查询的 CTE 追踪与部分日期粒度识别；扫描错误时禁止生成或覆盖契约。
- **v0.8.0**：识别普通分组、跨表同名列、下层去重与截行及命名窗口漂移；支持逐字段的只读迁移预览。
- **v0.9.1**：维护版本，在不改变公开 v1 接口的前提下强化错误处理与输入校验。
- **v0.9.0**：稳定边界版本。冻结 CLI 退出码、JSON v1、Markdown / HTML 结构、Action 输入输出与契约 v1；统一 CLI / GUI / HTML 的完整字段值与诊断；完成 v0.7.1 / v0.8.0 旧契约兼容和发布验收。
- **v1.0.0-rc.1**：正式版门槛候选。补充外连接顺序、重复关联、顶层 `DISTINCT` 与 `QUALIFY` 漂移检测；报告跨文件同别名的未登记指标；扩展 10 种方言回归矩阵；完成 v0.7.1–v0.9.x 旧契约与双平台桌面打包流程验证。
- **v1.0.0**：首个稳定版，基于完成正式版门槛验收的 v1.0.0-rc.1 发布。
- **v1.0.1**：区分无效路径与无 SQL 变更，识别 glob 范围内已删除的来源，拒绝空白筛选参数引起的意外写回。
- **v1.1.0**：新增可选的 JUnit XML 与 SARIF 2.1.0 报告，保留原有输出和退出码。
- **后续**：GitLab CI / pre-commit、准确性与性能优化。CSV/Parquet 结果口径比较单独评估。

---

## License / Contributing / 文档

- License: [Apache-2.0](LICENSE)
- 贡献指南：[CONTRIBUTING.md](CONTRIBUTING.md)
- 变更记录：[CHANGELOG.md](CHANGELOG.md)
- 方言说明：[docs/dialect-notes.md](docs/dialect-notes.md)
- 契约 schema：[docs/contract-schema.md](docs/contract-schema.md)
- 公开接口：[docs/public-interface.md](docs/public-interface.md)
- Action 文档：[docs/github-action.md](docs/github-action.md)

## 作者与致谢

- **作者**：GitHub：https://github.com/emmy470 ｜  Gitee：https://gitee.com/KingSleyF
