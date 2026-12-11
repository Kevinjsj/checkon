param(
  [switch]$NoTunnelForeground
)

$ErrorActionPreference = "Stop"
$ProjectRoot = "C:\projects\checkon"
$WebRoot = Join-Path $ProjectRoot "web"
$PgBin = "C:\Users\Donga\pgsql\pgsql\bin\postgres.exe"
$PgData = Join-Path $ProjectRoot "data\issue_dev_5433\cluster"
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Uvicorn = Join-Path $ProjectRoot ".venv\Scripts\uvicorn.exe"
$Cloudflared = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
if (-not (Test-Path $Cloudflared)) {
  $cmd = Get-Command cloudflared -ErrorAction SilentlyContinue
  if ($cmd) { $Cloudflared = $cmd.Source }
}

function Test-LocalPort([int]$Port) {
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
    $ok = $iar.AsyncWaitHandle.WaitOne(400, $false)
    if ($ok) { $client.EndConnect($iar); return $true }
    return $false
  } catch {
    return $false
  } finally {
    $client.Dispose()
  }
}

$logDir = Join-Path $ProjectRoot "logs\public_tunnel"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

# 1. PostgreSQL (5433)
if (-not (Test-LocalPort 5433)) {
  Write-Host "[1/5] Starting PostgreSQL (5433)..."
  Start-Process -FilePath $PgBin -ArgumentList @("-D", $PgData, "-p", "5433") `
    -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir "pg_out.log") `
    -RedirectStandardError (Join-Path $logDir "pg_err.log") | Out-Null
  for ($i = 0; $i -lt 30; $i++) { if (Test-LocalPort 5433) { break }; Start-Sleep -Milliseconds 500 }
} else {
  Write-Host "[1/5] PostgreSQL (5433) already listening."
}

# 2. FastAPI backend (8000)
if (-not (Test-LocalPort 8000)) {
  Write-Host "[2/5] Starting FastAPI backend (8000)..."
  Start-Process -FilePath $Uvicorn -ArgumentList @("checkon.main:app", "--host", "127.0.0.1", "--port", "8000") `
    -WorkingDirectory $ProjectRoot -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "api_out.log") `
    -RedirectStandardError (Join-Path $logDir "api_err.log") | Out-Null
  for ($i = 0; $i -lt 30; $i++) { if (Test-LocalPort 8000) { break }; Start-Sleep -Milliseconds 500 }
} else {
  Write-Host "[2/5] FastAPI backend (8000) already listening."
}

# 3. Worker
$workerRunning = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -like "*checkon.worker*" }
if (-not $workerRunning) {
  Write-Host "[3/5] Starting background worker..."
  Start-Process -FilePath $VenvPython -ArgumentList @("-m", "checkon.worker") `
    -WorkingDirectory $ProjectRoot -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "worker_out.log") `
    -RedirectStandardError (Join-Path $logDir "worker_err.log") | Out-Null
} else {
  Write-Host "[3/5] Background worker already running."
}

# 4. Next.js frontend (3000)
if (-not (Test-LocalPort 3000)) {
  Write-Host "[4/5] Starting Next.js frontend (3000)..."
  Start-Process -FilePath "cmd.exe" -ArgumentList @("/c", "npm run dev -- --port 3000") `
    -WorkingDirectory $WebRoot -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "web_out.log") `
    -RedirectStandardError (Join-Path $logDir "web_err.log") | Out-Null
  for ($i = 0; $i -lt 40; $i++) { if (Test-LocalPort 3000) { break }; Start-Sleep -Milliseconds 500 }
} else {
  Write-Host "[4/5] Next.js frontend (3000) already listening."
}

# 5. Single-origin proxy (8080)
if (-not (Test-LocalPort 8080)) {
  Write-Host "[5/5] Starting single-origin proxy (8080)..."
  Start-Process -FilePath "node" -ArgumentList @((Join-Path $ProjectRoot "scripts\public_proxy.mjs")) `
    -WorkingDirectory $ProjectRoot -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir "proxy_out.log") `
    -RedirectStandardError (Join-Path $logDir "proxy_err.log") | Out-Null
  for ($i = 0; $i -lt 20; $i++) { if (Test-LocalPort 8080) { break }; Start-Sleep -Milliseconds 300 }
} else {
  Write-Host "[5/5] Single-origin proxy (8080) already listening."
}

if ($NoTunnelForeground) {
  Write-Host "Local services + proxy (http://127.0.0.1:8080) ready."
  exit 0
}

Write-Host ""
Write-Host "=== Launching Cloudflare Quick Tunnel (Ctrl+C to close external access) ===" -ForegroundColor Cyan
& $Cloudflared tunnel --url http://127.0.0.1:8080
