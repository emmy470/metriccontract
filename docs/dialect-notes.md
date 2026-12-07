# SQL 方言验证笔记

验证日期：2026-12-07
依赖：`sqlglot >= 30, < 31`（本地验证版本 30.38）

`metriccontract` 只解析 SQL、抽取 AST 语义，不连接数据库、不执行 SQL。方言支持的目标是「同一套指标抽取规则在四种主流数仓方言上得到一致的指纹」，不是完整 SQL 编译器。

## 验证矩阵

每种方言至少验证以下三类 SQL：

| 场景 | 样例 | 抽取结果 |
|---|---|---|
| 聚合 + 过滤 | `SUM(paid_amount) ... WHERE pay_status = 'PAID'` | `aggregate=sum`, `filters` 包含状态条件 |
| 去重计数 | `COUNT(DISTINCT order_id)` | `aggregate=count_distinct`, `distinct_keys=[order_id]` |
| 日期分组 + JOIN | `date_trunc('month', pay_date)`, `LEFT JOIN dim ...` | `time_grain=month`, `joins` 包含关联表与条件 |

四种方言（Hive / Doris / Presto / ClickHouse）均在 `tests/test_extract.py::test_four_dialects_extract_same_core` 与本地手工样例中通过。

## 方言差异与处理

### Hive

- 日期分区常见 `dt`、`stat_date`、`pay_date`，作为字符串比较。
- `date_format(dt, 'yyyy-MM')` 在 AST 中会转成 `TIME_TO_STR`，工具从格式串推导 `month`。
- 双引号在 Hive 中可能被解析为字符串字面量；标识符建议用反引号。

### Doris

- 支持 Hive 风格 `date_trunc`、`date_format`、`COUNT(DISTINCT)`。
- 复杂窗口/物化视图语法可能超出 v0.1 归一化范围；解析失败会在报告中定位，不会静默跳过。

### Presto / Trino

- `date_trunc('week', ts)`、`date_format` 可解析。
- 部分函数名与 Hive 不同，但归一化后函数名会统一为大写；业务语义比较不受影响。

### ClickHouse

- 支持 `count(DISTINCT ...)`、`date_trunc`。
- `toDate`、`toString` 等函数会保留在表达式中；如果换了同义函数，可能被识别为 `expression` 变化（`warn`），需人工确认。

## 已知限制

1. 自定义 UDF、宏、模板变量（如 `${bizdate}`）无法推断语义，建议在 baseline 中手工登记或使用稳定的函数名。
2. 多语句文件按分号切分；极少数方言的过程体（存储过程、复杂 `BEGIN ... END`）可能解析失败。
3. `date_format` 的格式串经过 sqlglot 转换后可能与原始写法不同；工具比较的是归一化结果，不是原文本。
4. v0.1 不推断 SQL 注释中的业务含义；注释改动不会产生指纹变化。
5. CTE 与 FROM 子查询会穿透过滤条件、JOIN 和基础表；包含 `UNION` 的数据源暂不自动推断，会显式报错而不是静默漏报。
6. 滚动窗口只推断日、月粒度；年、周等其他 interval 单位不会被猜测为近似天数。

## 复现

```bash
python - <<'PY'
import sqlglot
sql = "SELECT SUM(amount) AS s FROM orders WHERE status = 'PAID'"
for dialect in ("hive", "doris", "presto", "clickhouse"):
    print(dialect, "ok", type(sqlglot.parse_one(sql, read=dialect)).__name__)
PY
```

完整自动化验证：

```bash
PYTHONPATH=src python -m unittest tests.test_extract -v
```
