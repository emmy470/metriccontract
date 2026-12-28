# 公开接口与兼容性（version 1，v0.9.0 起）

本页冻结 v0.9.0 起对外可依赖的接口。v0.9.x 与 v1.x 只做向后兼容的增量；
删除或重命名字段、改变字段类型或含义、改变退出码语义，都需要先升级接口版本并保留旧格式说明。

## 1. CLI 退出码

`check`、`report`、`diff` 使用同一组退出码：

| 退出码 | 含义 |
|---|---|
| `0` | 无达到 `fail_on` 阈值的变更，且不存在阻断错误 |
| `1` | 存在达到 `fail_on` 阈值的漂移 |
| `2` | 契约、YAML、SQL 解析或输入错误；存在 `error` 指标（同名歧义、无法判定等）；参数错误 |

优先级：`report.has_error`（任意 `error` 指标或 `severity=error` 的扫描问题）始终返回 `2`，
不受 `--fail-on never` 影响。无错误时：

- `fail_on=breaking`：仅 `breaking` 变更返回 `1`；
- `fail_on=warn`（默认）：`warn` 或 `breaking` 返回 `1`，仅 `info` 返回 `0`；
- `fail_on=never`：返回 `0`。

`unscanned` 表示用户显式缩小检查范围（`--path` 或 GUI 导入）导致的未检查指标，
不计入 `error`，也不单独改变退出码，但会在所有输出与报告中明确标记为「未检查」。

### 增量检查范围（v1.0.1）

- `--changed` 先校验 SQL 范围，再应用排除规则和 Git 变更筛选。显式 `--path` 需匹配现有 SQL 或本次 Git 差异中的已删除 SQL。
- 路径无效或 glob 未命中时，`check` 和 `report` 报告扫描错误，`accept` 和 `accept --dry-run` 拒绝操作，退出码均为 `2`。
- 有效范围内没有 SQL 变更时，`check` 和 `report` 返回 `0`，`scan_issues` 中提供 `info` 提示。范围内仅有已删除来源时，即使 `scanned_files` 为 `0`，已登记基线的对应指标仍按 `missing` 和现有阈值判定。
- 显式传入空白的 `--path`、`--metric` 或 `--base-ref` 属于参数错误，退出码为 `2`。

## 2. `check --format json`（`version: 1`）

顶层固定字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `version` | `1` | JSON 报告格式版本 |
| `summary` | object | 汇总信息 |
| `config_path` | string / null | 契约路径；`diff` 命令为 `null` |
| `excluded_metrics` | list[string] | 被排除的指标名 |
| `items` | list[item] | 指标结果 |
| `scan_issues` | list[issue] | 文件/语句级扫描问题 |

`summary` 固定字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `items` | object | 键为 `pass`、`drift`、`new`、`missing`、`error`；仅当存在未检查项时额外包含 `unscanned` |
| `changes` | object | `breaking` / `warn` / `info` 字段变更计数 |
| `scanned_files` | integer | 实际扫描的 SQL 文件数 |
| `excluded` | integer | 排除数量 |
| `has_error` | boolean | 存在 `error` 指标或 `severity=error` 的扫描问题时为 `true` |
| `has_warn_or_breaking` | boolean | 存在 `warn` 或 `breaking` 字段变更时为 `true` |

`items[]` 固定字段：`metric`、`source`、`status`、`diff`、`message`。
`status` 取值：`pass`、`drift`、`new`、`missing`、`error`、`unscanned`。

`diff` 为 `null` 或对象，对象固定字段：`metric`、`base_digest`、`head_digest`、
`changes`、`new_metric`、`removed_metric`、`error`。
`changes[]` 固定字段：`field`、`severity`、`before`、`after`、`message`；
其中 `severity` 取值为小写 `breaking` / `warn` / `info`，`before` / `after` 保持原始 JSON 类型与完整内容。

`scan_issues[]` 固定字段：`source`、`line`、`message`、`severity`（`info` / `warn` / `error`）。

未知字段在 `version: 1` 中只允许以向后兼容的增量方式追加；现有字段不得删除或改义。
固定字段集合与示例见 `tests/fixtures/report_v1_snapshot.json`。

## 3. `accept --dry-run --format json`

`--format json` 仅允许与 `--dry-run` 一起使用；扫描错误或匹配歧义返回 `2`，不输出 JSON，也不写文件。

顶层固定字段：`version`（`1`）、`config_path`、`written`（始终为 `false`）、`changes`、
`skipped_missing`、`skipped_out_of_scope`、`excluded`。

`changes[]` 固定字段：`metric`、`source`、`line`、`action`（`update` / `add`）、`fields`。
`fields[]` 固定字段：`field`、`before`、`after`。

## 4. Markdown 报告结构

`check --format markdown`、`report --format md` 与 Action 的 PR 评论共用同一结构：

1. 以隐藏 marker `<!-- metriccontract-report -->` 开头（`render_markdown(..., marker=False)` 可省略）；
2. `## metriccontract — 指标口径检查`；
3. 一行中文状态汇总与严重等级计数；
4. 存在 `error` 或 `unscanned` 时输出固定提示「检查不完整：存在未检查或无法判定的项目。」；
5. `### 指标状态`：列为「指标 / 状态 / 最高等级 / 差异数 / SQL 来源 / 说明」，覆盖所有指标；
6. `### 字段级差异`：列为「指标 / 字段 / 等级 / 变更前 / 变更后 / 说明」，完整展示字段值，不截断；
7. 存在未判定项时的 `### 未检查或无法判定` 列表（状态标签为中文：错误 / 未检查）；
8. 存在扫描问题时 `### 扫描问题`，严重等级显示为大写 `ERROR` / `WARN` / `INFO`；
9. 末尾修复与更新基线提示。

当检查不完整时，不会输出「✅ 未发现口径漂移。」，而是输出「已判定项无字段变更。」或列出实际变更。

## 5. HTML 报告结构

`report --format html` 与 GUI 导出的单文件 HTML 无外部依赖，包含固定区块：

- 汇总行与「口径健康概览」：始终显示六个状态卡片（通过 / 漂移 / 新增 / 缺失 / 错误 / 未检查）；
- 「指标状态分布」：已判定项通过率、已判定数量 / 总数、不完整提示与状态条；
- 「字段变更等级」：`BREAKING` / `WARN` / `INFO` 计数条；
- 「指标状态」表：列为「指标 / 状态 / 最高等级 / 差异数 / SQL 来源 / 说明」；
- 「字段级差异」表：列为「指标 / 字段 / 等级 / 变更前 / 变更后 / 说明」，完整展示值；
- 存在扫描问题时的「扫描问题」列表。

## 6. GitHub Action 输入与输出

输入固定为：`config`（默认 `metriccontract.yaml`）、`path`（默认空）、`fail_on`（默认 `breaking`）、
`comment`（默认 `true`）、`changed`（默认 `false`）、`base_ref`（默认空）、`python_version`（默认 `3.11`）。

输出固定为：

| 输出 | 说明 |
|---|---|
| `exit-code` | `metriccontract check` 捕获到的 `0` / `1` / `2` |
| `report-path` | Markdown 报告路径（默认 `metriccontract-report.md`） |

行为约定：

- `changed=true` 必须同时提供 `base_ref`，否则 Action 直接失败；
- CLI 在生成 Markdown 前失败（如契约文件缺失、YAML 语法错误）时，Action 仍写入包含错误详情的 Markdown 报告并追加到 Step Summary；
- PR 评论使用隐藏 marker 查找并更新同一条评论；评论权限不足、网络错误、报告缺失或为空时只输出提示，不改变检查退出码；
- 最终门禁始终以捕获到的 `exit-code` 为准，评论步骤失败不会覆盖检查结果。

## 7. 契约 `version: 1`

`metriccontract.yaml` 的顶层、`metric`、`baseline`、`fingerprint`、`severity`、`exclude`
字段定义见 [contract-schema.md](contract-schema.md)。`version: 1` 的字段类型与语义保持稳定。

v1.0.0 在 `fingerprint.extras` 中新增 `query.join_order`、`query.join_repeats`、
`query.select_distinct`、`query.qualify` 四个可选语义键，不改变契约版本号、CLI 退出码、
JSON `version: 1` 或 Action 输入输出。旧契约缺少这些键时：

- 当前 SQL 同样未使用对应特性（当前值为 `'{}'`）不产生差异；
- 当前 SQL 使用了外连接顺序、重复关联、顶层 `DISTINCT` 或 `QUALIFY` 时，按旧基线缺键为
  「未知（`warn`）」提示，并要求只读预览后再人工确认写回；
- 不得把缺少的键自动当成已知空值，也不自动改写旧契约。

## 8. JUnit XML 与 SARIF 2.1.0（v1.1.0）

`check` 和 `diff` 通过 `--format junit` 或 `--format sarif` 把单份 UTF-8 报告写入标准输出。
`report` 使用相同的渲染器，分别写入 `<out>/metriccontract-report.xml` 或
`<out>/metriccontract-report.sarif`，标准输出只提示文件路径。默认格式及 Action 的 Markdown 评论不变。

~~~bash
metriccontract check --config examples/demo-warehouse/metriccontract.yaml --format junit
metriccontract diff --base examples/fingerprints/gmv_base.yaml --head examples/fingerprints/gmv_head.yaml --format sarif
~~~

第一条命令返回 `0`，含 4 个通过用例；第二条使用故意漂移的指纹，返回 `1`，报告包含
`time_grain` 和 `filters` 两个字段的变化。纯指纹比较没有 SQL 文件位置。

| 指标状态 | JUnit XML | SARIF 2.1.0 |
|---|---|---|
| `pass` | 通过，若仅有信息级差异则保留在 `system-out` | 计入汇总，不生成告警 |
| `drift` | `failure` | `metriccontract.drift`，按最高变更等级映射 `breaking → error`、`warn → warning` |
| `new` | `skipped`，尚无可核对的基线 | `metriccontract.new`，`note` |
| `missing` | `failure` | `metriccontract.missing`，`warning` |
| `error` | `error` | `metriccontract.error`，`error` |
| `unscanned` | `skipped`，未进入本次检查 | `metriccontract.unscanned`，`note` |

**退出码与结论分开**。`--fail-on` 仅按第 1 节决定进程退出码，不能把真实的漂移或缺失改成通过。
例如 `--fail-on never` 下缺失仍是 JUnit 失败，进程返回 `0`；输入、扫描或判定错误仍返回 `2`。
流水线若按 JUnit 失败数另设门禁，其结果可能比 CLI 更严格。

**扫描诊断**。JUnit 使用 `testsuites/testsuite`，每个指标对应一个 `metriccontract.metric` 用例；
每条扫描错误另记一个 `metriccontract.scan` 错误用例，因而用例数可以大于指标数。两层计数均按实际用例汇总。
SARIF 每个非通过指标对应一条结果，`properties` 保留指标名、状态和已有的完整字段变更。
扫描错误另记为 `metriccontract.scan`，存在错误时 `invocations[0].executionSuccessful` 为 `false`。
扫描警告与提示写入 JUnit 套件 `system-out` 和 SARIF `toolExecutionNotifications`，不算通过；
有效范围内无 SQL 变更时为零用例、零告警。`runs[0].properties.summary` 与 JSON v1 的 `summary` 同口径。

**位置与失败路径**。相对 SQL 来源以契约目录为基准，SARIF 输出以运行目录为基准的 URI，
外部绝对路径使用 `file:` URI，统一斜杠并编码中文、空格和保留字符。仅在有依据时写入
`region.startLine`，指向匹配语句的起始行或实际诊断行，不猜测列号。缺失、未检查、歧义或文件未知时不构造位置。
参数解析成功后，若遇到契约缺失、YAML 损坏或 Git 不可用等可处理错误，两种格式仍生成错误报告；
命令行语法错误或输出目录不可写时返回 `2`，不保证生成报告。报告仅在本地生成，可能包含 SQL 片段与路径，上传前应检查内容。
