# metriccontract Action

Composite GitHub Action for `metriccontract`. See [../docs/github-action.md](../docs/github-action.md).

```yaml
- uses: emmy470/metriccontract/action@v0.9.0
  with:
    config: metriccontract.yaml
    fail_on: breaking
    comment: true
```

只检查 PR 变更 SQL：

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: emmy470/metriccontract/action@v0.9.0
  with:
    config: metriccontract.yaml
    changed: true
    base_ref: ${{ github.event.pull_request.base.sha }}
```

`changed: true` 必须同时提供 `base_ref`，否则 Action 会失败，避免在干净 checkout 中静默通过。生产仓库建议固定版本 tag，或进一步固定到 commit SHA。

检查结果始终以捕获到的 `0` / `1` / `2` 退出码为准。PR 评论权限不足或评论步骤失败不会覆盖检查结果，Step Summary 始终保留完整报告；CLI 未能生成 Markdown 时，Action 会写入包含错误详情的失败报告。详见 [公开接口](../docs/public-interface.md)。
