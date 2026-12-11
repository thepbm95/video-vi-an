<#
.SYNOPSIS
    Chay / khoi dong lai / dung Vi An Studio (API + worker) o nen, mo trinh duyet.
.PARAMETER Port
    Cong HTTP (mac dinh 8000). Studio chi nghe tren 127.0.0.1.
.PARAMETER KhoiDongLai
    Dung ban dang chay (neu co) roi chay lai.
.PARAMETER Dung
    Chi dung ban dang chay roi thoat.
.PARAMETER KhongMoTrinhDuyet
    Khong tu mo trinh duyet.
.PARAMETER ThuKho
    Chi in lenh, khong chay gi.
#>
[CmdletBinding()]
param(
    [int]$Port = 8000,
    [switch]$KhoiDongLai,
    [switch]$Dung,
    [switch]$KhongMoTrinhDuyet,
    [switch]$ThuKho
)
$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = "1"
$goc = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $goc
$url = "http://127.0.0.1:$Port"
$pidFile = Join-Path $goc "data\chay.pids"
$logDir = Join-Path $goc "data\logs"

function Test-Health {
    try {
        $reply = Invoke-WebRequest -Uri ($url + "/api/health") -UseBasicParsing -TimeoutSec 3
        return ($reply.StatusCode -eq 200)
    } catch { return $false }
}

function Stop-Running {
    if (-not (Test-Path $pidFile)) { return }
    foreach ($line in (Get-Content $pidFile)) {
        $id = 0
        if ([int]::TryParse($line.Trim(), [ref]$id) -and $id -gt 0) {
            $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
            if ($proc) {
                Write-Host ("Dung tien trinh " + $id + " (" + $proc.ProcessName + ")") -ForegroundColor Yellow
                if (-not $ThuKho) { & taskkill /PID $id /T /F 2>$null | Out-Null }
            }
        }
    }
    if (-not $ThuKho) { Remove-Item $pidFile -ErrorAction SilentlyContinue }
}

if ($ThuKho) {
    Write-Host "[CHAY KHO] uv run alembic -c apps/api/alembic.ini upgrade head"
    Write-Host ("[CHAY KHO] uv run uvicorn vian_studio.main:create_app --factory --host 127.0.0.1 --port " + $Port)
    Write-Host "[CHAY KHO] uv run python -m vian_studio.worker"
    Stop-Running
    exit 0
}

if ($Dung) { Stop-Running; Write-Host "Da dung." -ForegroundColor Green; exit 0 }

if ((Test-Health) -and -not $KhoiDongLai) {
    Write-Host ("Studio dang chay: " + $url) -ForegroundColor Green
    if (-not $KhongMoTrinhDuyet) { Start-Process $url }
    exit 0
}
if ($KhoiDongLai) { Stop-Running }

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Chua co uv. Chay scripts\cai-dat.ps1 truoc." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path (Join-Path $goc "apps\web\out"))) {
    Write-Host "Chua build giao dien (apps\web\out). Chay scripts\cai-dat.ps1 truoc." -ForegroundColor Red
    exit 1
}
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

Write-Host ">> Cap nhat co so du lieu..." -ForegroundColor Yellow
& uv run alembic -c apps/api/alembic.ini upgrade head
if ($LASTEXITCODE -ne 0) { Write-Host "Cap nhat co so du lieu that bai." -ForegroundColor Red; exit $LASTEXITCODE }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$api = Start-Process -FilePath "uv" -ArgumentList @("run", "uvicorn", "vian_studio.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "$Port") -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir "api-$stamp.log") -RedirectStandardError (Join-Path $logDir "api-$stamp.err.log")
$worker = Start-Process -FilePath "uv" -ArgumentList @("run", "python", "-m", "vian_studio.worker") -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir "worker-$stamp.log") -RedirectStandardError (Join-Path $logDir "worker-$stamp.err.log")
Set-Content -Path $pidFile -Value @($api.Id, $worker.Id)

Write-Host ">> Cho studio len..." -ForegroundColor Yellow
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    if ($api.HasExited) { break }
    if (Test-Health) { $ready = $true; break }
}
if (-not $ready) {
    Write-Host ("Studio khong len duoc. Xem nhat ky: " + $logDir) -ForegroundColor Red
    Stop-Running
    exit 1
}
Write-Host ("Studio dang chay: " + $url + "  (dung: scripts\chay.ps1 -Dung)") -ForegroundColor Green
if (-not $KhongMoTrinhDuyet) { Start-Process $url }
exit 0
