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

$env:PYTHONUTF8 = "1"

function Test-LocalPort([int]$Port) {
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(400)
        if ($ok -and $client.Connected) { $client.EndConnect($iar); $client.Close(); return $true }
        $client.Close(); return $false
    } catch { return $false }
}

$sidecar = Join-Path $Root ".runtime\node\pg_server.mjs"
if (-not (Test-LocalPort 5432) -and (Test-Path $sidecar)) {
    $nodeExe = if ($env:SERVICEPILOT_NODE) { $env:SERVICEPILOT_NODE }
        elseif (Test-Path "E:\Nodejs\node.exe") { "E:\Nodejs\node.exe" } else { "node" }
    Write-Host "[ServicePilot] Starting embedded PostgreSQL/pgvector runtime..." -ForegroundColor Cyan
    Start-Process -FilePath $nodeExe -ArgumentList @($sidecar, (Join-Path $Root ".runtime\pglite-data"), "5432", "127.0.0.1") -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 40; $i++) { Start-Sleep -Milliseconds 500; if (Test-LocalPort 5432) { break } }
}

if (-not (Test-LocalPort 5432)) {
    Write-Warning "PostgreSQL is not listening on 5432. Start Docker Compose (db service) or configure SERVICEPILOT_DB_URL."
}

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
