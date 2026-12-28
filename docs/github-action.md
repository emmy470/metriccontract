# GitHub Action 使用说明

Action 源码：[action/action.yml](../action/action.yml)

## 最小接入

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

## 只检查 PR 变更 SQL

`changed: true` 适合大仓库增量检查。Action 运行在干净 checkout 中，因此必须同时提供 `base_ref`；缺少时 Action 会直接失败，避免误扫 0 个文件后静默通过。

```yaml
jobs:
  metric-contract:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: emmy470/metriccontract/action@v1.1.0
        with:
          config: metriccontract.yaml
          changed: true
          base_ref: ${{ github.event.pull_request.base.sha }}
```

`fetch-depth: 0` 必须保留；浅克隆可能找不到 base SHA。启用增量检查时：

- 有效范围内没有 SQL 变更时，返回 `0`，报告用 `INFO` 说明没有变更，不显示“未发现口径漂移”。
- `path` 可以是 SQL 文件、目录或 glob。删除的 SQL 仍参与范围匹配，已登记的来源可判为 `missing`。
- 若范围既未命中现有 SQL，也未命中本次删除的 SQL，则返回 `2`。即使设置 `fail_on: never`，也不会放过输入错误。

## 输入

| 输入 | 默认值 | 说明 |
|---|---|---|
| `config` | `metriccontract.yaml` | 契约文件路径 |
| `path` | 空 | 覆盖扫描路径；为空时使用契约 `sql_paths` / `source` |
| `fail_on` | `breaking` | `breaking` / `warn` / `never` |
| `comment` | `true` | 是否创建/更新 PR 评论 |
| `changed` | `false` | 只处理 Git 变更文件；PR 中推荐开启 |
| `base_ref` | 空 | `changed: true` 时必填，推荐 `github.event.pull_request.base.sha` |
| `python_version` | `3.11` | Python 版本 |

## 输出

| 输出 | 说明 |
|---|---|
| `exit-code` | `metriccontract check` 捕获的 `0` / `1` / `2` |
| `report-path` | Markdown 报告路径 |

检查结果始终由最终门禁按 `exit-code` 判定：`0` 通过、`1` 达到 `fail_on` 阈值、
`2` 为契约/输入/解析错误或无法唯一判定；`2` 不受 `fail_on: never` 影响。

## 评论行为

报告包含隐藏 marker：

```html
<!-- metriccontract-report -->
```

Action 会查找当前 PR 中带 marker 的评论：

- 找到则 `PATCH` 更新；
- 未找到则 `POST` 新建；
- 查找已有评论支持分页，最多扫描最近 10 页（每页 100 条）；
- 报告缺失或为空、网络失败、HTTP 403/404 权限不足均不会覆盖检查结果，只输出警告；
- 连续 push 不会堆叠多条评论。

## 失败报告与 Step Summary

Action 会始终把 Markdown 报告追加到 `GITHUB_STEP_SUMMARY`。若 CLI 在生成
Markdown 前失败（例如契约文件缺失或 YAML 语法错误），Action 会生成包含退出码
和错误日志的失败报告，再执行评论与最终门禁。评论步骤使用 `continue-on-error`，
不会改变检查退出码。

公开接口与兼容性边界见 [public-interface.md](public-interface.md)。

## 安全注意

1. 拉取请求来自 fork 时，默认 `GITHUB_TOKEN` 可能没有写评论权限；建议 `comment: false` 只保留 Step Summary。即使保持 `comment: true`，权限失败也不会覆盖检查结果。
2. 核心检查不执行 SQL、不连库、不读取密钥。
3. 不要把真实数据或连接串写入 `examples/`。
4. `changed: true` 且缺少 `base_ref` 会直接失败；这是故意的安全保护。
5. 生产仓库建议固定 Action 版本 tag，或进一步固定到 commit SHA。

## 本地验证 Action 逻辑

```bash
PYTHONPATH=src python -m metriccontract check \
  --config examples/demo-warehouse/metriccontract.yaml \
  --format markdown --ci
```

增量模式本地验证：

```bash
PYTHONPATH=src python -m metriccontract check \
  --config examples/demo-warehouse/metriccontract.yaml \
  --changed --base-ref origin/main
```
