<p align="center">
  <img src="https://raw.githubusercontent.com/emmy470/metriccontract/main/assets/logo.png" width="112" alt="metriccontract logo">
</p>

# metriccontract

**给数据指标口径写单元测试。**

扫描数仓 SQL，把 `SUM / COUNT DISTINCT / WHERE / GROUP BY / JOIN` 抽成语义指纹；改动 SQL 后与基线比对，在 PR 阶段指出「GMV 的哪条口径变了」，并用稳定退出码拦截。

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
通过 3 · 漂移 1 · 新增 0 · 缺失 0 · 错误 0；变更 breaking=2 warn=0 info=0

| 指标 | 字段 | 等级 | 变更前 | 变更后 |
|---|---|---|---|---|
| gmv_daily | time_grain | BREAKING | day | week |
| gmv_daily | filters | BREAKING | pay_status = 'PAID' | pay_status IN ('PAID','SHIPPED') |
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

# 需要最新未发布版本时：
pipx install "git+https://github.com/emmy470/metriccontract.git"
```

### Windows 单文件（免 Python）

Windows 10/11 x64 可直接下载单文件程序，无需安装 Python：

- [下载 metriccontract-0.4.1-windows-x86_64.exe](https://github.com/emmy470/metriccontract/releases/download/v0.4.1/metriccontract-0.4.1-windows-x86_64.exe)
- 文件大小：23.67 MiB（24,823,821 字节）
- SHA256：`16ba507e5b6ec4f63fb95d5951638835c593f2c998a68a7029a4d202ab8cb4cc`

```powershell
Get-FileHash .\metriccontract-0.4.1-windows-x86_64.exe -Algorithm SHA256
.\metriccontract-0.4.1-windows-x86_64.exe --version
.\metriccontract-0.4.1-windows-x86_64.exe gui --check-runtime
.\metriccontract-0.4.1-windows-x86_64.exe check --config metriccontract.yaml
```

该文件为未签名的 PyInstaller 单文件程序；如 Windows SmartScreen 提示未知发布者，请先核对 SHA256 再运行。

### 0.2.0 升级提示

窗口函数与 CTE/子查询指标的指纹格式或语义上下文已修正；从 0.1.0 升级后，请重新生成或人工更新这些指标的 baseline。

### 0.2.1 升级提示

新增 `accept`、`exclude` 与 `--changed`，不改变已有指纹格式，因此从 0.2.0 升级无需重建 baseline。

### 0.3.0 升级提示

新增本地 GUI，不改变指纹格式或检查语义，因此从 0.2.x 升级无需重建 baseline。

### 0.4.0 升级提示

新增默认契约生成、可视化健康面板、LOGO 与单文件图标，不改变指纹格式；从 0.3.x 升级无需重建 baseline。

### 0.4.1 升级提示

修复同一 SQL 文件中带编号的同名指标误报缺失。保留原同名条目及自动生成记录的旧契约可直接复检。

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
| `metriccontract report` | 生成 Markdown / 独立 HTML 报告 | 周报、审计、PR 附件 |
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

`init` 只产出**候选**：指标名来自 SQL 别名，没有别名时自动派生；生成后应人工确认名称、描述、owner 与 `source`。已有输出文件时默认拒绝覆盖，使用 `--force`。

### `check`

```bash
metriccontract check \
  --config metriccontract.yaml \
  --format markdown \
  --fail-on warn
```

输出格式：`text` / `json` / `markdown`。

只检查本次 Git 变更涉及的 SQL：

```bash
# 工作区相对 HEAD 的改动
metriccontract check --changed

# CI / PR：与目标分支比较
metriccontract check --changed --base-ref origin/main
```

`--base-ref` 必须与 `--changed` 一起使用。删除的 SQL 文件仍会参与判断，对应指标会报告为 `missing`；本次没有 SQL 变更时扫描 0 个文件并正常通过。

退出码：

| 退出码 | 含义 |
|---|---|
| `0` | 无 warn/breaking 漂移（取决于 `--fail-on`） |
| `1` | 存在达到阈值的漂移 |
| `2` | 契约、YAML、SQL 解析或配置错误 |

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
- SQL 缺失时保留原基线，不删除指标。
- 任一扫描文件存在解析错误时整体拒绝写回。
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
- 没有契约文件时，导入 SQL 后可直接运行检查，或点击「生成默认契约…」；默认契约会把当前 SQL 指纹登记为 baseline；
- 多选导入 SQL 文件或目录；未导入时使用契约中的 `sql_paths` / `source`，导入后只扫描这些路径，未包含的已登记指标会显示为缺失；
- 按指标查看通过、漂移、新增、缺失和扫描错误；
- 顶部健康概览显示状态计数、通过率、漂移/缺失指标和字段变更等级柱状图；
- 选中指标后查看字段级 diff 及 breaking / warn / info 等级；
- 填写变更原因后确认写回基线；只允许写回已登记指标的漂移或缺 baseline 项，不会自动登记 SQL 中出现的新指标；
- 导出独立 HTML 报告；
- 使用 F5 或 Ctrl+Enter 重新检查。

启动前可检查 Tkinter 环境：

```bash
metriccontract gui --check-runtime
```

GUI 仍然只解析本地 SQL，不连数据库、不执行 SQL、不上传 SQL 或数据。Linux 无桌面环境需要 Tkinter 与虚拟显示；Windows 单文件程序已包含运行所需组件。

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
      - uses: emmy470/metriccontract/action@v0.4.1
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
  - uses: emmy470/metriccontract/action@v0.4.1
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

当前版本覆盖 `hive`、`doris`、`presto`、`clickhouse`，并额外接受 `spark` / `trino`。见 [docs/dialect-notes.md](docs/dialect-notes.md)。

**Q4：SQL 解析失败怎么办？**

`check` 会定位文件与行号，返回退出码 `2`；不会静默跳过解析错误。无法解析的方言特性可按文档降级为手工维护 baseline。

**Q5：为什么 `init` 不直接改我的 SQL？**

口径识别是半自动的。`init` 只生成候选，名称、描述、owner、严重等级需要人确认，避免工具替你定义业务。

**Q6：别名、空格、大小写变化会报错吗？**

不会。规范化会消除这些噪音；但字符串字面量大小写会保留，因为 `'PAID'` 与 `'paid'` 在某些数据库里语义不同。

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
- **后续**：SARIF / JUnit、GitLab CI / pre-commit。
- **v1.0 候选**：CSV/Parquet 导出与仓库口径对比，连接「SQL 口径」与「结果口径」。

---

## License / Contributing / 文档

- License: [Apache-2.0](LICENSE)
- 贡献指南：[CONTRIBUTING.md](CONTRIBUTING.md)
- 变更记录：[CHANGELOG.md](CHANGELOG.md)
- 方言说明：[docs/dialect-notes.md](docs/dialect-notes.md)
- 契约 schema：[docs/contract-schema.md](docs/contract-schema.md)
- Action 文档：[docs/github-action.md](docs/github-action.md)

## 作者与致谢

- **作者**：GitHub：https://github.com/emmy470 ｜  Gitee：https://gitee.com/KingSleyF
