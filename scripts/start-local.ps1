<#
.SYNOPSIS
    Starts the Vị An AI Video Studio in local mode (127.0.0.1 loopback only).
.PARAMETER Port
    HTTP port to bind (default 8000).
.PARAMETER DryRun
    Prints configuration and commands without starting services.
#>
[CmdletBinding()]
param(
    [int]$Port = 8000,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repoRoot

# Chỉ nghe trên 127.0.0.1: studio chỉ phục vụ chính máy này (không có PIN, không qua mạng).
$hostAddr = "127.0.0.1"
$migrateCmd = "uv run alembic -c apps/api/alembic.ini upgrade head"
$apiCmd = "uv run uvicorn vian_studio.main:create_app --factory --host $hostAddr --port $Port"
$workerCmd = "uv run python -m vian_studio.worker"
$localUrl = "http://${hostAddr}:${Port}"

if ($DryRun) {
    Write-Host "[DRY-RUN] Local Mode Startup Configuration:" -ForegroundColor Cyan
    Write-Host "  Host:             $hostAddr"
    Write-Host "  Port:             $Port"
    Write-Host "  Web/API URL:      $localUrl"
    Write-Host "  Workers:          1 uvicorn worker (single process)"
    Write-Host "  Planned Commands:"
    Write-Host "    1. Migrate:     $migrateCmd"
    Write-Host "    2. API Server:  $apiCmd"
    Write-Host "    3. Worker:      $workerCmd"
    exit 0
}

Write-Host "=== Khởi động Vị An AI Video Studio (Chế độ Local) ===" -ForegroundColor Green
Write-Host "Host: $hostAddr | Port: $Port"

# 1. Chạy Alembic migrate trước
Write-Host "`n>> Đang cập nhật cơ sở dữ liệu (Alembic)..." -ForegroundColor Yellow
cmd /c $migrateCmd
if ($LASTEXITCODE -ne 0) {
    Write-Error "Chạy Alembic migration thất bại với mã lỗi ${LASTEXITCODE}. Hủy khởi động."
    exit $LASTEXITCODE
}

# 2. Khởi chạy API server và Background worker
Write-Host "`n>> Đang khởi chạy API server (1 uvicorn worker)..." -ForegroundColor Yellow
$apiProcess = Start-Process -FilePath "uv" -ArgumentList "run uvicorn vian_studio.main:create_app --factory --host $hostAddr --port $Port" -PassThru

Write-Host ">> Đang khởi chạy Background worker..." -ForegroundColor Yellow
$workerProcess = Start-Process -FilePath "uv" -ArgumentList "run python -m vian_studio.worker" -PassThru

Write-Host "`n========================================================" -ForegroundColor Green
Write-Host "  Vị An AI Video Studio đang chạy tại:"
Write-Host "  -> $localUrl" -ForegroundColor Cyan
Write-Host "  (Nhấn Ctrl+C để dừng toàn bộ dịch vụ)"
Write-Host "========================================================`n" -ForegroundColor Green

try {
    while ($true) {
        Start-Sleep -Seconds 1
        if ($apiProcess.HasExited) {
            Write-Warning "API process đã dừng đột ngột với mã thoát $($apiProcess.ExitCode)."
            break
        }
        if ($workerProcess.HasExited) {
            Write-Warning "Worker process đã dừng đột ngột với mã thoát $($workerProcess.ExitCode)."
            break
        }
    }
} finally {
    Write-Host "`n>> Đang dừng toàn bộ cây tiến trình Vị An Studio (taskkill /T /F)..." -ForegroundColor Yellow
    if ($apiProcess -and -not $apiProcess.HasExited) {
        cmd /c "taskkill /PID $($apiProcess.Id) /T /F" 2>$null
    }
    if ($workerProcess -and -not $workerProcess.HasExited) {
        cmd /c "taskkill /PID $($workerProcess.Id) /T /F" 2>$null
    }
    Write-Host "Đã dừng tất cả dịch vụ an toàn." -ForegroundColor Green
}
exit 0
