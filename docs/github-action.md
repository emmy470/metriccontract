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
      - uses: emmy470/metriccontract/action@v0.7.1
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
      - uses: emmy470/metriccontract/action@v0.7.1
        with:
          config: metriccontract.yaml
          changed: true
          base_ref: ${{ github.event.pull_request.base.sha }}
```

`fetch-depth: 0` 必须保留；浅克隆可能找不到 base SHA。PR 中删除的 SQL 会继续用于判定 `missing`，没有 SQL 变更时扫描 0 个文件并正常通过。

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
| `exit-code` | `metriccontract check` 的退出码 |
| `report-path` | Markdown 报告路径 |

## 评论行为

报告包含隐藏 marker：

```html
<!-- metriccontract-report -->
```

Action 会查找当前 PR 中带 marker 的评论：

- 找到则 `PATCH` 更新；
- 未找到则 `POST` 新建；
- 网络失败不会覆盖检查结果，只输出警告；
- 连续 push 不会堆叠多条评论。

## 安全注意

1. 拉取请求来自 fork 时，默认 `GITHUB_TOKEN` 可能没有写评论权限；此时建议 `comment: false`，只保留 Step Summary。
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
