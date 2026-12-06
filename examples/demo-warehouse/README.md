# demo-warehouse

完全合成的演示仓：3 张表、4 个指标、1 个故意引入的漂移。

```powershell
# 从项目根目录运行
$env:PYTHONPATH = "src"
python -m metriccontract check --config examples/demo-warehouse/metriccontract.yaml

# 把故意漂移覆盖到一份临时副本，观察 breaking 拦截
powershell -File examples/demo-warehouse/run-demo.ps1
```

`drift/` 目录不在契约的 `sql_paths` 中，只有 `run-demo.ps1` 会把它复制到临时目录。
