# metriccontract.yaml 契约 schema

版本：`version: 1`
默认文件名：`metriccontract.yaml`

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
检查和基线写回优先在 `source` 内匹配完整指纹，其余同名候选按契约和 SQL 中的出现顺序一一配对。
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
| `joins` | list[string] | `left join demo_regions ON o.region_id = r.region_id` |
| `currency` | string/null | `CNY` |
| `timezone` | string/null | `Asia/Shanghai` |
| `extras` | map[string,string] | `window.1.partition_by: region_id`、`window.1.frame: DEFAULT`、`rolling_window: rolling_30d` |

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
- 表别名与列限定符（过滤/表达式比较时）；
- `IN (...)` 元素顺序；
- `AND` / `OR` 连接项顺序；
- 数字字面量形式（`1` / `1.0`）；
- 原有六种数仓方言中，`DATE '2020-01-01'` 与 `'2020-01-01'`；
- `GROUP BY` 序号与对应投影表达式。

以下差异会保留：

- 字符串内容，包括大小写、空格和前导零；`'123'` 与 `123` 不合并；
- 改变布尔或算术优先级的括号；
- 比较方向（`>` 与 `>=`）；
- 日期窗口边界；
- join 的表；
- 去重键；
- 币种、时区。

`tsql`、`mysql`、`postgres`、`oracle` 的表达式按契约方言序列化，保留引号内的标识符及类型转换，不换用 Hive 语法。识别出的日期分组表达式、行数限制及受其影响的排序记录在 `extras` 中。

**旧基线兼容**：契约格式保持不变，不自动重写。旧版本可能已把部分括号或字符串内容归一化掉，不能从指纹反推原 SQL。若这些指标在首次复检时产生差异，先用原始基准 SQL 核实，再有针对地预览并接受变更。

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
