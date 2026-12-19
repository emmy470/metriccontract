# SQL 方言验证笔记

依赖：`sqlglot >= 30, < 31`

`metriccontract` 只解析 SQL、抽取指标指纹，不连接数据库、不执行 SQL，也不验证数据库版本、表结构或权限。每个契约设置一种 `defaults.dialect`；不同方言的 SQL 请分开生成契约。

```bash
metriccontract init --path warehouse/sql --dialect tsql --out metriccontract.yaml
metriccontract check --config metriccontract.yaml
```

桌面版生成契约前使用「新契约方言」选择。已有契约始终以 `defaults.dialect` 为准。

## 验证矩阵

以下用例覆盖 10 种可选方言的共同能力，不代表各数据库的完整语法或运行时兼容性：

| 场景 | 样例 | 抽取结果 |
|---|---|---|
| 聚合 + 过滤 | `SUM(paid_amount) ... WHERE pay_status = 'PAID'` | `aggregate=sum`, `filters` 包含状态条件 |
| 去重计数 | `COUNT(DISTINCT order_id)` | `aggregate=count_distinct`, `distinct_keys=[order_id]` |
| 日期分组 + JOIN | 各方言原生日期函数、`LEFT JOIN dim ...` | `joins` 包含关联表与条件；月改日时检查定位到 `time_grain` |
| 普通维度分组 | `GROUP BY o.region_id` 改为 `GROUP BY o.channel_id` | `extras.query.group_by` 报告 `breaking` |
| 关联表同名列 | `SUM(o.amount)` 改为 `SUM(r.amount)` | `extras.metric.column_sources` 报告 `warn`；仅改表别名不报告漂移 |
| 下层去重与截行 | 取消 CTE 的 `SELECT DISTINCT`；子查询的 `ORDER BY id LIMIT 10` 改成 `LIMIT 20` | `extras.query.source_distinct` / `extras.query.source_slice` 报告 `breaking` |
| 命名窗口 | `WINDOW w AS (PARTITION BY region_id)` 改成按 `channel_id` 分区 | `extras.metric.window_specs` 默认报告 `warn`；等价改名、展开为内联不漂移 |
| 顶层结果去重 | `SELECT SUM(amount)` 改为 `SELECT DISTINCT SUM(amount)` | `extras.query.select_distinct` 报告 `breaking` |
| 外连接顺序与重复关联 | 交换 `LEFT JOIN` 与普通 `JOIN` 的书写顺序；重复写同一 `CROSS JOIN` | `extras.query.join_order` / `extras.query.join_repeats` 默认报告 `warn` |
| `QUALIFY` 过滤 | ClickHouse `QUALIFY ROW_NUMBER() ... <= 1` 改为 `<= 2` | `extras.query.qualify` 沿用 `severity.filters`，默认 `breaking` |
| CTE / FROM 子查询 | CTE 或 FROM 子查询中的 `WHERE status = 'PAID'` 改为 `'REFUNDED'` | `filters` 报告 `breaking` |
| 非 SELECT 集合来源 | FROM 子查询或顶层结果使用 `UNION ALL` 等集合运算 | 明确报告暂不支持，返回 `2`，不产生候选 |

10 种方言的合成样例在 `tests/test_dialects.py` 中验证：基础聚合、去重计数、过滤、关联、时间粒度漂移（`test_common_features_and_date_grain_drift_in_every_dialect`）、CTE 与 FROM 子查询过滤漂移、顶层 `DISTINCT`、外连接顺序漂移，以及不支持的 UNION 来源阻断。Hive 使用 `DATE_FORMAT`，Doris、Presto、Spark 和 Trino 使用各自的 `DATE_TRUNC`，ClickHouse 使用 `dateTrunc`。

普通分组与跨表列归属的合成回归见 `tests/test_accuracy.py`，包含 Hive、SQL Server、MySQL、PostgreSQL 和 Oracle 的代表性语句，以及自连接、普通 CTE 和派生表。跨表聚合或分组键请显式使用表限定符；没有表结构时，不猜测未限定列归属。推荐使用显式分组表达式，避免依赖数据库版本、会话设置或输出别名的解析优先级。

同一组回归还验证了下层 `LIMIT` / `OFFSET`、SQL Server `TOP`、Oracle `FETCH`、选行排序（含 `NULLS FIRST/LAST`），以及 PostgreSQL、MySQL、Spark 的命名窗口样例。`PERCENT`、`WITH TIES` 等可解析的截行选项也保留。不带排序的截行只比对数量等规则，不推断实际选中哪些行。

| 新增方言 | 契约值（可用别名） | 覆盖的代表性场景 |
|---|---|---|
| SQL Server | `tsql`（`sqlserver`、`sql server`、`mssql`） | 方括号标识符、`TOP`、`ISNULL`、`DATEADD` 滚动过滤、`DATETRUNC`（SQL Server 2022+）、普通 `GO` 批次分隔 |
| MySQL | `mysql` | 反引号标识符、`IFNULL`、`LIMIT`、`DATE_FORMAT`、`DATE_SUB ... INTERVAL` |
| PostgreSQL | `postgres`（`postgresql`） | 带引号标识符、CTE、`DATE_TRUNC`、`INTERVAL`、聚合 `FILTER` |
| Oracle SQL / PL/SQL | `oracle`（`plsql`、`pl/sql`） | `NVL`、`TRUNC`、`ADD_MONTHS`；简单匿名块或单个存储过程中的静态查询 |

四种新增方言的专有语法也在 `tests/test_dialects.py` 中验证。对这些方言，识别出的日期分组表达式、查询级行数限制及对应排序保留在 `extras` 中；其他方言不因此自动记录相同字段。

## 方言差异与处理

### Hive

- 日期分区常见 `dt`、`stat_date`、`pay_date`，作为字符串比较。
- `date_format(dt, 'yyyy-MM')` 和 `date_format(dt, 'yyyy-MM-dd')` 分别识别为 `month` 和 `day`。
- 双引号在 Hive 中可能被解析为字符串字面量；标识符建议用反引号。

### Doris

- 已验证 `DATE_TRUNC(paid_at, 'month')` 和 `COUNT(DISTINCT)`；日期函数的参数顺序应按目标数据库选用。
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
5. CTE 与 FROM 子查询会穿透过滤条件、JOIN 和基础表。`CREATE TABLE/VIEW AS` 与 `INSERT ... SELECT` 中被解析为查询的部分也做这类分析。未产生指标且不被指标依赖的查询不做口径穿透；沿指标的 `FROM` 或 `JOIN` 追踪时遇到集合运算，或聚合查询的顶层为集合运算，仍报告抽取错误。
6. 滚动窗口只推断日、月粒度；年、周等其他 interval 单位不会被猜测为近似天数。
7. 所有方言在初始化时遇到扫描错误均返回 `2`，不创建或覆盖契约；`--force` 和 `--dry-run` 也不会跳过扫描错误。`check` 对扫描错误同样返回 `2`。
8. 普通维度只以定义指标的 `SELECT` 为边界；不判定 `GROUP BY ALL`、`ROLLUP`、`CUBE`、`GROUPING SETS` 等复杂分组。遇到不支持的分组或无法确定的指标列、分组列归属时返回 `2`。普通 CTE 和派生表仅追踪能唯一定位的投影，不猜测表结构、派生列位置别名、递归或子查询表达式中的列来源。
9. 下层去重与截行追踪指标使用的 `FROM` / `JOIN` 来源链。暂不推断 `DISTINCT ON`、派生通配投影的去重键、`LIMIT BY` 或查询括号外再截行；顶层 `DISTINCT ON` 等复杂去重同样明确返回 `2`。下层排序序号无法展开或命名窗口引用缺失、循环、属性冲突时返回 `2`。建议改用显式投影、排序表达式或内联窗口。
10. 命名窗口追踪参与指标的窗口、可绑定的下层投影及下层去重和选行表达式，不从外层借用定义。未引用的 `WINDOW` 声明不影响指纹。`QUALIFY` 条件按指标所在 `SELECT` 作用域记录，嵌套来源按路径一并追踪；普通过滤的跨表同名列归属仍不保证传播，这不是通用列血缘检查器。外连接顺序按保守策略记录，若同一层同时含可交换的内部关联，调整顺序可能提示 `warn` 供人工复核。

`QUALIFY` 依赖方言解析器支持；Presto / Trino 等不支持该语法的解析器会在扫描时返回解析错误（退出码 `2`），不会静默跳过。只有解析成功的 SQL 才可能生成指纹。

## 复现

```bash
PYTHONPATH=src python -m unittest tests.test_extract tests.test_dialects -v
```
