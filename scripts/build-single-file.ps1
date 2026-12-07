[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$OutputDir = "dist"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pyproject = Join-Path $root "pyproject.toml"
$version = & $Python -c "import pathlib, sys, tomllib; print(tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))['project']['version'])" $pyproject
if ($LASTEXITCODE -ne 0) {
    throw "Unable to read the project version."
}

$dist = Join-Path $root $OutputDir
$work = Join-Path $root ".tmp\pyinstaller-build"
New-Item -ItemType Directory -Force $dist | Out-Null
New-Item -ItemType Directory -Force $work | Out-Null
$asset = Join-Path $dist "metriccontract-$version-windows-x86_64.exe"
if (Test-Path -LiteralPath $asset) {
    Remove-Item -LiteralPath $asset -Force
}

Push-Location $root
try {
    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --distpath $dist `
        --workpath $work `
        "packaging\metriccontract.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed."
    }

    $built = Join-Path $dist "metriccontract.exe"
    Move-Item -Force $built $asset

    & $asset --version
    if ($LASTEXITCODE -ne 0) {
        throw "Single-file smoke test failed."
    }
    $hash = (Get-FileHash -Algorithm SHA256 $asset).Hash.ToLowerInvariant()
    Write-Host "Built: $asset"
    Write-Host "SHA256: $hash"
}
finally {
    Pop-Location
}
