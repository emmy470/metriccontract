# metriccontract Action

Composite GitHub Action for `metriccontract`. See [../docs/github-action.md](../docs/github-action.md).

```yaml
- uses: emmy470/metriccontract/action@v0.2.1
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
- uses: emmy470/metriccontract/action@v0.2.1
  with:
    config: metriccontract.yaml
    changed: true
    base_ref: ${{ github.event.pull_request.base.sha }}
```

`changed: true` 必须同时提供 `base_ref`，否则 Action 会失败，避免在干净 checkout 中静默通过。生产仓库建议固定版本 tag，或进一步固定到 commit SHA。
