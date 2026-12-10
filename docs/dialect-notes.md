# SQL 方言验证笔记

依赖：`sqlglot >= 30, < 31`

`metriccontract` 只解析 SQL、抽取指标指纹，不连接数据库、不执行 SQL，也不验证数据库版本、表结构或权限。每个契约设置一种 `defaults.dialect`；不同方言的 SQL 请分开生成契约。

```bash
metriccontract init --path warehouse/sql --dialect tsql --out metriccontract.yaml
metriccontract check --config metriccontract.yaml
```

桌面版生成契约前使用「新契约方言」选择。已有契约始终以 `defaults.dialect` 为准。

## 验证矩阵

每种方言至少验证以下三类 SQL：

| 场景 | 样例 | 抽取结果 |
|---|---|---|
| 聚合 + 过滤 | `SUM(paid_amount) ... WHERE pay_status = 'PAID'` | `aggregate=sum`, `filters` 包含状态条件 |
| 去重计数 | `COUNT(DISTINCT order_id)` | `aggregate=count_distinct`, `distinct_keys=[order_id]` |
| 日期分组 + JOIN | `date_trunc('month', pay_date)`, `LEFT JOIN dim ...` | `time_grain=month`, `joins` 包含关联表与条件 |

四种方言（Hive / Doris / Presto / ClickHouse）均在 `tests/test_extract.py::test_four_dialects_extract_same_core` 与本地手工样例中通过。

| 新增方言 | 契约值（可用别名） | 覆盖的代表性场景 |
|---|---|---|
| SQL Server | `tsql`（`sqlserver`、`sql server`、`mssql`） | 方括号标识符、`TOP`、`ISNULL`、`DATEADD` 滚动过滤、`DATETRUNC`（SQL Server 2022+）、普通 `GO` 批次分隔 |
| MySQL | `mysql` | 反引号标识符、`IFNULL`、`LIMIT`、`DATE_FORMAT`、`DATE_SUB ... INTERVAL` |
| PostgreSQL | `postgres`（`postgresql`） | 带引号标识符、CTE、`DATE_TRUNC`、`INTERVAL`、聚合 `FILTER` |
| Oracle SQL / PL/SQL | `oracle`（`plsql`、`pl/sql`） | `NVL`、`TRUNC`、`ADD_MONTHS`；简单匿名块或单个存储过程中的静态查询 |

四种新增方言以 `tests/test_dialects.py` 验证生成契约、基线复查和字段级漂移。识别出的日期分组表达式、行数限制及对应排序保留在 `extras` 中；旧方言的指纹格式不变。

## 方言差异与处理

### Hive

- 日期分区常见 `dt`、`stat_date`、`pay_date`，作为字符串比较。
- `date_format(dt, 'yyyy-MM')` 在 AST 中会转成 `TIME_TO_STR`，工具从格式串推导 `month`。
- 双引号在 Hive 中可能被解析为字符串字面量；标识符建议用反引号。

### Doris

- 支持 Hive 风格 `date_trunc`、`date_format`、`COUNT(DISTINCT)`。
- 复杂窗口/物化视图语法可能超出当前归一化范围；解析失败会在报告中定位，不会静默跳过。

### Presto / Trino

- `date_trunc('week', ts)`、`date_format` 可解析。
- 部分函数名与 Hive 不同，但归一化后函数名会统一为大写；业务语义比较不受影响。

### ClickHouse

- 支持 `count(DISTINCT ...)`、`date_trunc`。
- `toDate`、`toString` 等函数会保留在表达式中；如果换了同义函数，可能被识别为 `expression` 变化（`warn`），需人工确认。

### Oracle PL/SQL

每个文件放一个 `BEGIN ... END;` / `DECLARE ... BEGIN ... END;` 匿名块，或一个 `CREATE [OR REPLACE] PROCEDURE` 定义；末尾可带 `/`。抽取过程体中直接写出的、带 `FROM` 的 `SELECT ... INTO`，指纹和命名来自查询本身，`INTO` 目标不计入口径。

```sql
CREATE OR REPLACE PROCEDURE calc_revenue(total OUT NUMBER) AS
BEGIN
    SELECT SUM(NVL(amount, 0)) AS revenue INTO total
    FROM orders
    WHERE status = 'PAID';
END calc_revenue;
/
```

只做静态提取，不跟踪参数或变量的运行时值。不支持动态 SQL、游标、变量初始化或赋值、异常处理、分支、循环、嵌套块、包、触发器及函数体；遇到超出范围的语句会报告错误。复杂过程请把用于定义指标的静态查询单独导出。

## 已知限制

1. 自定义 UDF、宏、模板变量（如 `${bizdate}`）无法推断语义，建议在 baseline 中手工登记或使用稳定的函数名。
2. SQL Server 的 `GO` 需独占一行（可带 `--` 注释），不支持 `GO <次数>`。SQL Server、MySQL、PostgreSQL 的过程式脚本不在验证范围内。
3. `date_format` 的格式串经过 sqlglot 转换后可能与原始写法不同；工具比较的是归一化结果，不是原文本。
4. 当前版本不推断 SQL 注释中的业务含义；注释改动不会产生指纹变化。
5. CTE 与 FROM 子查询会穿透过滤条件、JOIN 和基础表；包含 `UNION` 的数据源暂不自动推断，会显式报错而不是静默漏报。
6. 滚动窗口只推断日、月粒度；年、周等其他 interval 单位不会被猜测为近似天数。
7. 四种新增方言生成契约时，发现扫描错误不会创建或覆盖基线；`check` 对错误返回 `2`。

## 复现

```bash
PYTHONPATH=src python -m unittest tests.test_extract tests.test_dialects -v
```
