param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = if ($env:SERVICEPILOT_PYTHON) {
    $env:SERVICEPILOT_PYTHON
} elseif (Test-Path "D:\Anaconda3\python.exe") {
    "D:\Anaconda3\python.exe"
} else {
    "python"
}

if (-not (Test-Path (Join-Path $Root "data\servicepilot.db"))) {
    Write-Host "[ServicePilot] First run: creating synthetic demo data..." -ForegroundColor Cyan
    & $Python -X utf8 (Join-Path $Root "backend\scripts\seed_demo.py")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$env:PYTHONUTF8 = "1"
Write-Host ""
Write-Host "  ServicePilot is starting..." -ForegroundColor Green
Write-Host "  URL:    http://$BindHost`:$Port" -ForegroundColor White
Write-Host "  Agent:  agent1 / Pilot-Demo-2027!" -ForegroundColor Gray
Write-Host "  Super:  supervisor1 / Pilot-Demo-2027!" -ForegroundColor Gray
Write-Host "  Press Ctrl+C to stop. All data is synthetic." -ForegroundColor DarkGray
Write-Host ""
Push-Location (Join-Path $Root "backend")
try {
    & $Python -m uvicorn app.main:app --host $BindHost --port $Port
} finally {
    Pop-Location
}
