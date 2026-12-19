# metriccontract.yaml 契约 schema

版本：`version: 1`
默认文件名：`metriccontract.yaml`

对外公开字段与兼容性承诺见 [公开接口与兼容性（version 1）](public-interface.md)。

## 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `version` | `1` | 是 | 当前只接受 `1` |
| `defaults.dialect` | string | 否 | `hive` / `doris` / `presto` / `clickhouse` / `spark` / `trino` / `tsql` / `mysql` / `postgres` / `oracle`，默认 `hive`。别名见[方言说明](dialect-notes.md) |
| `defaults.timezone` | string | 否 | 默认时区，写入指纹 |
| `defaults.currency` | string | 否 | 默认币种，写入指纹 |
| `sql_paths` | list[string] | 否 | 目录、文件或 glob（相对契约文件） |
| `metrics` | list[metric] | 否 | 指标列表；新增项目可由 `init` 生成 |
| `exclude` | object | 否 | 排除不参与检查的路径或指标 |
| `fail_on` | `breaking` / `warn` / `never` | 否 | `check` 默认退出阈值，默认 `warn` |

## exclude

```yaml
exclude:
  paths:
    - "legacy/**"
  metrics:
    - "debug_*"
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `paths` | list[string] | 相对契约文件的目录前缀或 glob；匹配大小写不敏感 |
| `metrics` | list[string] | 指标名 glob；匹配大小写不敏感 |

被排除的路径不会进入扫描；被排除的指标不参与漂移、新增、缺失判定，也不会被 `accept` 写回。排除数量会出现在摘要中。

## metric

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | string | 是 | 全局唯一指标名 |
| `description` | string | 否 | 业务解释 |
| `source` | string | 否 | SQL 文件路径（相对契约文件）；比 `sql_paths` 更精确 |
| `sql_alias` | string | 否 | SQL 中抽取出的别名或派生名，省略时通常使用 `name` |
| `owner` | string | 否 | 负责人或团队 |
| `tags` | list[string] | 否 | 自定义标签 |
| `baseline` | object | 否 | 缺失表示「新增指标」，`check` 输出 `info` |
| `severity` | object | 否 | 覆盖字段级默认等级 |

同一 SQL 文件内有多处同名指标时，自动生成的契约用编号区分 `name`，并用 `sql_alias` 记录抽取到的名称。
检查和基线写回优先在 `source` 内匹配完整指纹；旧基线缺字段时，只有现有证据能唯一配对才继续。无法唯一匹配时报告错误，不以出现顺序猜测。
旧契约保留原同名指标条目及自动生成的描述或首次登记说明时，可直接检查带编号的指标。

## baseline

| 字段 | 类型 | 说明 |
|---|---|---|
| `fingerprint` | object | 指标语义指纹 |
| `recorded_at` | string | 登记日期，建议 `YYYY-MM-DD` |
| `reason` | string | 为什么登记/更新基线 |

## fingerprint

| 字段 | 类型 | 示例 |
|---|---|---|
| `metric` | string | `gmv_daily` |
| `model` | string | `demo_orders` |
| `aggregate` | string | `sum`、`count`、`count_distinct`、`avg`、`ratio` |
| `expression` | string | `SUM(paid_amount)` |
| `filters` | list[string] | `pay_status = 'PAID'`、`having: SUM(x) > 10` |
| `time_grain` | string | `day`、`week`、`month`、`year`、`rolling_30d`、`none` |
| `time_column` | string/null | `pay_date` |
| `distinct_keys` | list[string] | `order_id` |
| `joins` | list[string] | ``left join demo_regions ON `demo_orders`.region_id = `demo_regions`.region_id`` |
| `currency` | string/null | `CNY` |
| `timezone` | string/null | `Asia/Shanghai` |
| `extras` | map[string,string] | `window.1.partition_by: region_id`、`window.1.frame: DEFAULT`、`rolling_window: rolling_30d` |

新生成的指纹在 `extras` 中记录以下语义字段：

| 键 | 字符串内容 | 判定 |
|---|---|---|
| `query.group_by` | 指标所在 `SELECT` 的普通分组表达式，按归一化后的名字排序去重并编码为 JSON 数组；无分组为 `'[]'` | 新增、删除或改变分组键均为 `breaking` |
| `metric.column_sources` | 多来源查询中带列归属的指标表达式（保留运算位置及自连接角色）；无需记录时为 `''` | 变化沿用 `severity.expression`，默认 `warn` |
| `query.source_distinct` | 实际参与指标的下层 `SELECT DISTINCT`；以来源位置为键、归一化后去重投影为值的 JSON 对象。无去重为 `'{}'` | 去重的增删、字段变化或作用位置变化为 `breaking` |
| `query.source_slice` | 下层行数限制、偏移、选行排序、选行选项及同层选行前的过滤；按来源位置保存为 JSON 对象。无截行为 `'{}'` | 截行变化为 `breaking` |
| `metric.window_specs` | 归一化后的实际窗口定义（分区、排序、框架），按表达式中的出现顺序记录，包含直接使用和可追踪的下层投影；无窗口为 `'[]'` | 变化沿用 `severity.expression`，默认 `warn` |
| `query.join_order` | 查询含 `LEFT` / `RIGHT` / `FULL` 外连接时，记录 `FROM` 与各关联的有序归一化签名（按作用域位置保存为 JSON 对象）；无外连接为 `'{}'` | 变化沿用 `severity.joins`，默认 `warn` |
| `query.join_repeats` | 同层重复出现的归一化关联签名及次数（仅记录次数大于 1 的项，按作用域位置保存为 JSON 对象）；无重复为 `'{}'` | 变化沿用 `severity.joins`，默认 `warn` |
| `query.select_distinct` | 指标所在顶层查询是否使用普通 `SELECT DISTINCT`（按作用域位置记录为 `"DISTINCT"`）；未使用为 `'{}'` | 增删为 `breaking`；`DISTINCT ON` 等复杂去重返回 `2` |
| `query.qualify` | 归一化后的 `QUALIFY` 条件（按作用域位置保存为 JSON 对象）；无 `QUALIFY` 为 `'{}'` | 变化沿用 `severity.filters`，默认 `breaking` |

这些字段不使用 `severity.extras`。对照 v0.8 / v0.9 旧基线缺少核心语义键时，按缺键为未知提示 `warn`；缺键不等同于已知的 `'[]'`、`'{}'` 或 `''`。v1.0 新增可选键的兼容规则见下文。

例如 `query.join_order` 的 `top` 值为有序数组（如 `["FROM orders","left join refunds ON ..."]`），`query.join_repeats` 的对象值为重复次数（如 `{"cross join regions":2}`）；相同 CTE 在不同来源位置被引用时分别记录。

**v1.0 可选键兼容**：`query.join_order`、`query.join_repeats`、`query.select_distinct`、
`query.qualify` 是 v1.0 新增的可选语义键。旧基线缺少这些键、当前 SQL 也未使用对应特性
（当前值为 `'{}'`）时不产生差异；如果当前 SQL 实际使用了外连接顺序、重复关联、顶层
`DISTINCT` 或 `QUALIFY`，则缺键仍按未知 `warn` 提示，不能自动当成已知空值。旧基线不会
被自动改写。顶层 `SELECT DISTINCT ON`、`DISTINCT ON` 或复杂去重结构无法唯一判定时返回
`2`，并定位到文件和行号。

下层来源以 `FROM` 和后续 `JOIN` 的位置从 `1` 编号，逐层记录，如 `1.2` 表示首个来源内部的第二个来源。同一 CTE 在不同位置被引用时分别记录；未被指标依赖的 CTE 不计入。命名窗口按所属 `SELECT` 展开；只改窗口名、或换成等价的内联 `OVER (...)` 不算变化。

## 默认严重等级

| 字段 | 默认等级 |
|---|---|
| `filters` | `breaking` |
| `time_grain` | `breaking` |
| `time_column` | `breaking` |
| `currency` | `breaking` |
| `timezone` | `breaking` |
| `expression` | `warn` |
| `aggregate` | `warn` |
| `distinct_keys` | `warn` |
| `joins` | `warn` |
| `model` | `warn` |
| `extras` | `info` |

## 归一化规则

以下差异视为噪音，不产生指纹变化：

- SQL 关键字、函数名及未加引号的标识符大小写；
- SQL 结构中的空白、换行和可证明冗余的括号；
- 仅改表别名且引用仍绑定到原来的表或自连接角色。过滤字段仍沿用去列限定符的归一化；带归属的表达式另外比较；
- `IN (...)` 元素顺序；
- `AND` / `OR` 连接项顺序；
- 数字字面量形式（`1` / `1.0`）；
- 原有六种数仓方言中，`DATE '2020-01-01'` 与 `'2020-01-01'`；
- 普通 `GROUP BY` 表达式顺序，以及支持按投影位置分组时的 `GROUP BY` 序号与对应表达式。

以下差异会保留：

- 字符串内容，包括大小写、空格和前导零；`'123'` 与 `123` 不合并；
- 改变布尔或算术优先级的括号；
- 比较方向（`>` 与 `>=`）；
- 日期窗口边界；
- join 的表；
- 普通分组维度及可确定的列归属；MySQL/PostgreSQL 的 `GROUP BY` 若直接引用 SELECT 输出别名，同时记录别名及对应投影，不假定它与显式表达式等价；
- 去重键；
- 币种、时区。

`tsql`、`mysql`、`postgres`、`oracle` 的表达式按契约方言序列化，保留引号内的标识符及类型转换，不换用 Hive 语法。识别出的日期分组表达式、行数限制及受其影响的排序记录在 `extras` 中。

**旧基线兼容**：契约格式保持不变，`check` 不重写 YAML。不能从旧指纹反推未记录的分组、列来源、下层去重、截行或窗口定义。同一 SQL 在旧契约中缺少新字段时默认返回 `1`（默认 `fail_on: warn`）；仅有补录告警时，`--fail-on breaking` 不拦截。对未记录列来源或窗口定义的旧基线，`check` 仍用旧表示比较相关 JOIN 或命名窗口表达式。在原始 SQL 上核对并接受后才写入新表示。SQL 解析、列归属或窗口引用无法判定时，检查与基线写回返回 `2`，不能调整 `fail_on` 跳过。

### 只读迁移预览

```bash
metriccontract accept --config metriccontract.yaml --metric revenue --dry-run --format json
```

对照原始基准 SQL 运行，可查看这次接受操作**计划写入**的内容：`changes` 列出目标指标、SQL 位置、`update` / `add` 及字段的 `before` / `after` 值；`written` 始终为 `false`。`skipped_missing`、`skipped_out_of_scope` 和 `excluded` 单独列出，不会写入。预览不判断差异是业务变更还是旧指纹补全，也不会删除指标或重排契约文本。

`accept --format json` 只允许与 `--dry-run` 一起用。扫描错误或目标指标无法唯一匹配时，预览返回 `2`，错误显示在标准错误流，不输出可供写回的 JSON。核对后请备份原契约，使用相同的 SQL 快照、范围和指标再决定是否接受。

## 检查范围与状态

- 已指定 `source` 时，该来源是匹配边界；不同文件中的同名指标不会补位。仅当来源在检查范围内且确认删除，或在成功解析的来源中找不到该实现，才报告 `missing`。
- 显式导入或 `--path` 范围外的指标报告 `unscanned`，不计入通过与缺失。JSON `version` 仍为 `1`，仅在存在未检查项时，`summary.items` 额外提供 `unscanned`。
- 解析或抽取失败、同名指标无法唯一匹配时报告 `error`，而不是缺失或口径变更。这些结果不会成为新基线；可修正 SQL 或补充明确的来源后再检查。

## 退出码

| 退出码 | 场景 |
|---|---|
| `0` | 已检查范围内无达到 `fail_on` 的变更，且无阻断错误 |
| `1` | 存在达到 `fail_on` 的变更 |
| `2` | 契约、YAML、SQL 解析或输入错误，或范围内无法唯一判定实现（不受 `fail_on` 影响） |

## 数据安全

- examples / fixtures 必须使用合成或脱敏数据；
- 不提交企业库名、客户名、连接串、密钥；
- 核心检查路径不发起网络请求。
