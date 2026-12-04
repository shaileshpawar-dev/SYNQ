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

# Started through WMI (Win32_Process.Create), not Start-Process: a child of
# this script would share its job object and console, so a launcher that
# kills its process tree on exit (some terminals, IDE task runners, agent
# harnesses) would take the server down with it. cmd.exe does the log
# redirection.
$Uvicorn = "`"$Python`" -m uvicorn app.api.main:app --host 127.0.0.1 --port $Port"
$CommandLine = "cmd.exe /d /c `"$Uvicorn 1>`"$OutLog`" 2>`"$ErrLog`"`""
$Startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
$Created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $CommandLine; CurrentDirectory = $Root; ProcessStartupInformation = $Startup }
if ($Created.ReturnValue -ne 0) {
    Write-Host "Could not start uvicorn (Win32_Process.Create returned $($Created.ReturnValue))." -ForegroundColor Red
    exit 1
}
$Launcher = $Created.ProcessId

$Url = "http://localhost:$Port"
$Healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    if (-not (Get-Process -Id $Launcher -ErrorAction SilentlyContinue)) { break }
    try {
        # 127.0.0.1, not localhost: uvicorn listens on IPv4 only, and
        # PowerShell 5.1 tries ::1 first and times out on every attempt.
        $Health = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 2
        $Healthy = $true
        break
    } catch { }
}
if (-not $Healthy) {
    Write-Host "SYNQ did not start. Last lines of $ErrLog :" -ForegroundColor Red
    if (Test-Path $ErrLog) { Get-Content $ErrLog -Tail 20 }
    exit 1
}

# The venv python.exe is a launcher that starts the real interpreter as a
# child, so record the process that actually owns the port.
$ServerPid = (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
if (-not $ServerPid) { $ServerPid = $Launcher }
$ServerPid | Set-Content (Join-Path $LogDir "uvicorn.pid")

Write-Host ""
Write-Host "SYNQ is running: $Url (process $ServerPid)" -ForegroundColor Green
Write-Host "  LLM backend: $($Health.llm_backend)  active: $($Health.active_llm)  key present: $($Health.credentials_present)"
Write-Host "  Logs: $OutLog"
Write-Host "        $ErrLog"
Write-Host "  Stop: Stop-Process -Id $ServerPid"
if (-not $NoBrowser) { Start-Process "$Url/dashboard" }
