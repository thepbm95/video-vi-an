<#
.SYNOPSIS
    Performs a safe backup of Vị An AI Video Studio: the SQLite database (online backup API) plus
    approved exports, music, voice, TTS and menu snapshots found under the data root.
    Reads database path from VIAN_DATABASE_URL.
    Excludes .env, session cookies, and secrets.
.PARAMETER Destination
    Optional destination path for backup. Defaults to $VIAN_BACKUP_ROOT, else <user profile>\VianBackups
    (outside data/), else <data_root>/backups when no user profile exists.
.PARAMETER DryRun
    Prints planned backup actions without copying or writing any data.
#>
[CmdletBinding()]
param(
    [string]$Destination = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
Set-Location $repoRoot

# 1. Đọc VIAN_DATABASE_URL từ môi trường hoặc .env (mặc định sqlite:///./data/vian.db)
$dbUrl = $env:VIAN_DATABASE_URL
$dataRoot = $env:VIAN_DATA_ROOT
$backupRootEnv = $env:VIAN_BACKUP_ROOT

$envFile = Join-Path $repoRoot ".env"
if (Test-Path $envFile) {
    $envLines = Get-Content -Path $envFile
    foreach ($line in $envLines) {
        $trimmed = $line.Trim()
        if ($trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) { continue }
        $parts = $trimmed.Split("=", 2)
        $k = $parts[0].Trim()
        $v = $parts[1].Trim().Trim('"').Trim("'")
        if ($k -eq "VIAN_DATABASE_URL" -and -not $dbUrl) { $dbUrl = $v }
        if ($k -eq "VIAN_DATA_ROOT" -and -not $dataRoot) { $dataRoot = $v }
        if ($k -eq "VIAN_BACKUP_ROOT" -and -not $backupRootEnv) { $backupRootEnv = $v }
    }
}

if (-not $dbUrl) {
    $dbUrl = "sqlite:///./data/vian.db"
}

# Kiểm tra giao thức sqlite:///
if (-not $dbUrl.StartsWith("sqlite:///")) {
    Write-Host "LỖI: backup.ps1 chỉ hỗ trợ cơ sở dữ liệu SQLite. URL hiện tại: $dbUrl" -ForegroundColor Red
    exit 1
}

# Trích xuất đường dẫn file SQLite thực tế
$rawDbPath = $dbUrl.Substring("sqlite:///".Length).Replace("/", "\")
if ([System.IO.Path]::IsPathRooted($rawDbPath)) {
    $resolvedDbPath = [System.IO.Path]::GetFullPath($rawDbPath)
} else {
    $resolvedDbPath = [System.IO.Path]::GetFullPath((Join-Path $repoRoot $rawDbPath))
}

# 2. Xác định thư mục sao lưu
if (-not $dataRoot) {
    $dataRoot = "data"
}
if (-not [System.IO.Path]::IsPathRooted($dataRoot)) {
    $dataRoot = Join-Path $repoRoot $dataRoot
}

$backupRoot = $Destination
if (-not $backupRoot -and $backupRootEnv) {
    $backupRoot = $backupRootEnv
}
if (-not $backupRoot) {
    # Outside data/ by default, so a damaged data folder does not take its backups with it.
    if ($env:USERPROFILE) {
        $backupRoot = Join-Path $env:USERPROFILE "VianBackups"
    } else {
        $backupRoot = Join-Path $dataRoot "backups"
    }
}
if (-not [System.IO.Path]::IsPathRooted($backupRoot)) {
    $backupRoot = Join-Path $repoRoot $backupRoot
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$targetBackupDir = Join-Path $backupRoot "backup-$timestamp"
$targetDbFile = Join-Path $targetBackupDir "vian.db"

# Thư mục dữ liệu quan trọng (tương đối so với data_root) được sao chép thêm cùng CSDL.
# Cố ý KHÔNG gồm: auth/ (khoá phiên), .env, backups/, handoff/, renders/ và temp/ (tạo lại được),
# raw/ và originals/ (video gốc rất lớn, sao chép riêng).
$mediaDirs = @("exports/approved", "music", "tts", "inbox/voice", "inbox/voiceover", "brand")

if ($DryRun) {
    Write-Host "[DRY-RUN] Backup Configuration:" -ForegroundColor Cyan
    Write-Host "  Database URL:         $dbUrl"
    Write-Host "  Resolved Database:    $resolvedDbPath"
    Write-Host "  Backup Root:          $backupRoot"
    Write-Host "  Target Directory:     $targetBackupDir"
    Write-Host "  Method:               Safe SQLite online backup API (python sqlite3.backup)"
    Write-Host "  Data Root:            $dataRoot"
    Write-Host "  Also copies:          $($mediaDirs -join ', ') (under <data_root>, into files/)"
    Write-Host "  Not copied:           auth/, .env, renders/, temp/, handoff/, raw/, originals/"
    Write-Host "  Security Policy:      Excludes .env, session secrets, and cookies strictly"
    exit 0
}

Write-Host "=== Bắt đầu sao lưu Vị An AI Video Studio ===" -ForegroundColor Green
Write-Host "Nguồn database: $resolvedDbPath"
Write-Host "Đích sao lưu:   $targetBackupDir"

if (-not (Test-Path $resolvedDbPath)) {
    Write-Warning "Không tìm thấy file database tại $resolvedDbPath. Tạo thư mục rỗng."
    New-Item -ItemType Directory -Path $targetBackupDir -Force | Out-Null
    exit 0
}

# Tạo thư mục đích
New-Item -ItemType Directory -Path $targetBackupDir -Force | Out-Null

# Chạy SQLite online backup an toàn qua python sqlite3
Write-Host "`n>> Đang thực hiện SQLite online backup..." -ForegroundColor Yellow
# Đường dẫn được truyền cho Python qua argv (không ghép vào mã nguồn): an toàn với dấu nháy,
# ký tự tiếng Việt và khoảng trắng trong đường dẫn. Không dùng cmd /c (tránh lỗi codepage).
# VIAN_BACKUP_PYTHON (tuỳ chọn) chỉ định python.exe thay cho `uv run python`.
$pyCode = "import sqlite3, sys; src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close(); print('DB backup completed successfully.')"
if ($env:VIAN_BACKUP_PYTHON) {
    & $env:VIAN_BACKUP_PYTHON -c $pyCode $resolvedDbPath $targetDbFile
} else {
    & uv run python -c $pyCode $resolvedDbPath $targetDbFile
}
if ($LASTEXITCODE -ne 0) {
    Write-Error "Sao lưu cơ sở dữ liệu thất bại với mã lỗi ${LASTEXITCODE}."
    exit $LASTEXITCODE
}

# Tính mã băm SHA-256 của file database đã sao lưu
$dbSize = (Get-Item $targetDbFile).Length
$sha256 = (Get-FileHash -Path $targetDbFile -Algorithm SHA256).Hash

# Sao chép bản xuất đã duyệt, nhạc, giọng, TTS và ảnh chụp thực đơn (nếu có).
$copiedDirs = @()
$fileCount = 0
foreach ($rel in $mediaDirs) {
    $src = Join-Path $dataRoot ($rel.Replace("/", "\"))
    if (-not (Test-Path -LiteralPath $src -PathType Container)) { continue }
    $dst = Join-Path (Join-Path $targetBackupDir "files") ($rel.Replace("/", "\"))
    New-Item -ItemType Directory -Path $dst -Force | Out-Null
    # Không đi theo liên kết/junction (tránh kéo dữ liệu ngoài data_root vào bản sao lưu).
    $stack = New-Object System.Collections.Generic.Stack[string]
    $stack.Push($src)
    while ($stack.Count -gt 0) {
        $dir = $stack.Pop()
        $outDir = Join-Path $dst ($dir.Substring($src.Length).TrimStart("\"))
        New-Item -ItemType Directory -Path $outDir -Force | Out-Null
        foreach ($item in Get-ChildItem -LiteralPath $dir -Force) {
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) { continue }
            if ($item.PSIsContainer) { $stack.Push($item.FullName); continue }
            Copy-Item -LiteralPath $item.FullName -Destination (Join-Path $outDir $item.Name) -Force
            $fileCount++
        }
    }
    $copiedDirs += $rel
}

# Tạo manifest ghi lại thông tin sao lưu và SHA-256
$manifestContent = @(
    "Vị An AI Video Studio Backup Manifest",
    "Timestamp: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
    "Database: vian.db ($dbSize bytes)",
    "SHA256: $sha256",
    "Source URL: $dbUrl",
    "Scope: database + files/ ($fileCount files from: $($copiedDirs -join ', '))",
    "Configured media folders: $($mediaDirs -join ', ')",
    "Excluded: .env, secrets, session cookies, auth/, renders/, temp/, handoff/, raw/, originals/"
) -join "`r`n"

Set-Content -Path (Join-Path $targetBackupDir "manifest.txt") -Value $manifestContent -Encoding UTF8

Write-Host "`n=== Sao lưu hoàn tất thành công! ===" -ForegroundColor Green
Write-Host "Thư mục sao lưu: $targetBackupDir"
Write-Host "Kích thước database: $dbSize bytes"
Write-Host "Mã băm SHA-256: $sha256"
Write-Host "Đã sao chép thêm $fileCount tệp (bản xuất đã duyệt, nhạc, giọng, TTS, thực đơn) vào: files\" 
Write-Host "`nLƯU Ý: video gốc (raw/, originals/) KHÔNG nằm trong bản sao lưu này - hãy sao chép riêng." -ForegroundColor Yellow
if ($backupRoot.StartsWith($dataRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    Write-Host "CẢNH BÁO: thư mục sao lưu nằm trong thư mục dữ liệu. Đặt VIAN_BACKUP_ROOT ra ngoài (tốt nhất là ổ khác)." -ForegroundColor Yellow
} elseif ([System.IO.Path]::GetPathRoot($backupRoot) -eq [System.IO.Path]::GetPathRoot($dataRoot)) {
    Write-Host "LƯU Ý: thư mục sao lưu cùng ổ đĩa với dữ liệu. Đặt VIAN_BACKUP_ROOT sang ổ khác (ví dụ D:\VianBackups) để chống hỏng ổ cứng." -ForegroundColor Yellow
}
exit 0
