<#
.SYNOPSIS
    Builds the Vị An AI Video Studio backend dependencies, runs migrations, and builds the frontend.
.PARAMETER DryRun
    Prints the commands that would be executed without running them.
.PARAMETER Extras
    Optional dependency groups to install, e.g. -Extras ml (default: none).
    The sync is never exact (--inexact): extras installed earlier are kept, not uninstalled.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$WithMl,
    [string[]]$Extras = @()
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repoRoot

# `-File` passes "ml,other" as one string: split it. Names go into a cmd line, so be strict.
$extraNames = @($Extras | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" })
if ($WithMl -and -not ($extraNames -contains "ml")) {
    $extraNames += "ml"
}
foreach ($name in $extraNames) {
    if ($name -notmatch "^[A-Za-z0-9][A-Za-z0-9_.-]*$") {
        Write-Error "Tên extra không hợp lệ: '$name'"
        exit 2
    }
}
$extraFlags = ($extraNames | ForEach-Object { "--extra $_" }) -join " "
# --inexact: a plain `uv sync` removes every package outside the selected extras (ml...).
$syncCommand = ("uv sync --inexact " + $extraFlags).Trim()

$commands = @(
    $syncCommand,
    "uv run alembic -c apps/api/alembic.ini upgrade head",
    "pnpm --dir apps/web install --frozen-lockfile",
    "pnpm --dir apps/web build"
)

if ($DryRun) {
    Write-Host "[DRY-RUN] Would execute the following build steps:" -ForegroundColor Cyan
    foreach ($cmd in $commands) {
        Write-Host "  -> $cmd"
    }
    exit 0
}

Write-Host "=== Bắt đầu xây dựng Vị An AI Video Studio ===" -ForegroundColor Green

foreach ($cmd in $commands) {
    Write-Host "`n>> Đang thực thi: $cmd" -ForegroundColor Yellow
    cmd /c $cmd
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Lệnh thất bại với mã lỗi ${LASTEXITCODE}: $cmd"
        exit $LASTEXITCODE
    }
}

$outDir = Join-Path $repoRoot "apps\web\out"
if (Test-Path $outDir) {
    Write-Host "`n=== Hoàn tất xây dựng thành công! Thư mục static export: $outDir ===" -ForegroundColor Green
} else {
    Write-Warning "Cảnh báo: Không tìm thấy thư mục xuất tĩnh $outDir sau khi build."
}
exit 0
