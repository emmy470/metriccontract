$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Resolve-Path (Join-Path $here "..\..")
$scratch = Join-Path $here ".scratch"
if (Test-Path $scratch) {
    $resolved = (Resolve-Path $scratch).Path
    if (-not $resolved.StartsWith((Resolve-Path $here).Path)) {
        throw "Refusing to delete a path outside the demo directory: $resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $scratch | Out-Null
Copy-Item -Recurse -Path (Join-Path $here "sql") -Destination (Join-Path $scratch "sql")
Copy-Item -Path (Join-Path $here "metriccontract.yaml") -Destination (Join-Path $scratch "metriccontract.yaml")

$env:PYTHONPATH = Join-Path $root "src"
Write-Host "`n=== 1. Baseline check (expected to pass) ===" -ForegroundColor Cyan
python -m metriccontract check --config (Join-Path $scratch "metriccontract.yaml")
if ($LASTEXITCODE -ne 0) { throw "Baseline check failed with exit code $LASTEXITCODE" }

Copy-Item -Force -Path (Join-Path $here "drift\ads_gmv_daily.sql") -Destination (Join-Path $scratch "sql\ads_gmv_daily.sql")
Write-Host "`n=== 2. Drift check (expected exit code 1) ===" -ForegroundColor Yellow
python -m metriccontract check --config (Join-Path $scratch "metriccontract.yaml") --format markdown
if ($LASTEXITCODE -ne 1) { throw "Expected exit code 1, got $LASTEXITCODE" }

New-Item -ItemType Directory -Force -Path (Join-Path $scratch "reports") | Out-Null
python -m metriccontract report --config (Join-Path $scratch "metriccontract.yaml") --format html --out (Join-Path $scratch "reports")
if ($LASTEXITCODE -ne 1) { throw "report command expected exit code 1, got $LASTEXITCODE" }
Write-Host "`nDemo finished. Reports: $scratch\reports" -ForegroundColor Green
