# SYNQ — run the API + dashboard natively on this PC (Mode A, no Docker).
#
#   powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1
#
# Uses .venv312 and the default local stores (SQLite / FAISS / NetworkX under
# data\). The app reads .env itself when it starts serving (app/api/main.py,
# load_env_for_serving); this script never reads or prints its values.
# The server runs as its own process, so it keeps running after this
# script (or the terminal) exits. Stop it with:
#   Stop-Process -Id (Get-Content reports\local-logs\uvicorn.pid)

param(
    [int]$Port = 8000,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv312\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Missing .venv312. Create it first:" -ForegroundColor Red
    Write-Host "  py -3.12 -m venv .venv312"
    Write-Host "  .venv312\Scripts\python -m pip install -r requirements-dev.txt"
    exit 1
}
if (-not (Test-Path (Join-Path $Root ".env"))) {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
    Write-Host "Created .env from .env.example. Fill in GEMINI_API_KEY, LLM_BACKEND=gemini, SYNQ_API_KEYS and SYNQ_ADMIN_API_KEY, then run this again." -ForegroundColor Yellow
    exit 1
}

Write-Host "Settings in .env (values are never shown):"
& $Python scripts\key_status.py
if ($LASTEXITCODE -ne 0) {
    Write-Host "Fix the settings marked ! above, then run this again." -ForegroundColor Yellow
    exit 1
}

$Busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($Busy) {
    Write-Host "Port $Port is already in use (process $($Busy[0].OwningProcess)). Is SYNQ already running? Try http://localhost:$Port/dashboard" -ForegroundColor Yellow
    exit 1
}

$LogDir = Join-Path $Root "reports\local-logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$OutLog = Join-Path $LogDir "uvicorn-$Stamp.out.log"
$ErrLog = Join-Path $LogDir "uvicorn-$Stamp.err.log"

$Proc = Start-Process -FilePath $Python `
    -ArgumentList @("-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", "$Port") `
    -WorkingDirectory $Root -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog `
    -WindowStyle Hidden -PassThru
$Proc.Id | Set-Content (Join-Path $LogDir "uvicorn.pid")

$Url = "http://localhost:$Port"
$Healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    if ($Proc.HasExited) { break }
    try {
        $Health = Invoke-RestMethod "$Url/health" -TimeoutSec 2
        $Healthy = $true
        break
    } catch { }
}
if (-not $Healthy) {
    Write-Host "SYNQ did not start. Last lines of $ErrLog :" -ForegroundColor Red
    if (Test-Path $ErrLog) { Get-Content $ErrLog -Tail 20 }
    exit 1
}

Write-Host ""
Write-Host "SYNQ is running: $Url (process $($Proc.Id))" -ForegroundColor Green
Write-Host "  LLM backend: $($Health.llm_backend)  active: $($Health.active_llm)  key present: $($Health.credentials_present)"
Write-Host "  Logs: $OutLog"
Write-Host "        $ErrLog"
Write-Host "  Stop: Stop-Process -Id $($Proc.Id)"
if (-not $NoBrowser) { Start-Process "$Url/dashboard" }
