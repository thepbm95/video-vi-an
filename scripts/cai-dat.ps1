<#
.SYNOPSIS
    Cai dat Vi An Studio (goi video-vi-an) tren Windows bang 1 lenh.
.DESCRIPTION
    Kiem tra va cai (hoi truoc): Python 3.12, uv, Node.js LTS, pnpm, FFmpeg.
    Roi: uv sync --extra ml, pnpm install + build giao dien, tao co so du lieu moi
    (alembic upgrade head) trong thu muc data\ cua goi, nap kien thuc vi-an\ (thuc don, thong tin
    quan, nhan mon, bai hoc, luat nha) va tuy chon NOI KHO CLIP CO SAN (nhap + phan tich clip
    da loc, khop lai nhan mon theo hash noi dung, uu tien, hoac theo ten file).
    Chay lai duoc nhieu lan: buoc nao xong roi thi bo qua.
.PARAMETER ThuKho
    Chay kho: chi kiem tra va in ra se lam gi, khong cai gi, khong ghi gi.
.PARAMETER DongY
    Tra loi "co" cho moi cau hoi cai phan mem (khong hoi lai).
.PARAMETER KhoClip
    Duong dan thu muc clip da loc de noi kho (bo qua cau hoi).
.PARAMETER BoQuaKhoClip
    Khong hoi va khong noi kho clip (noi sau bang scripts\noi-kho-clip.ps1).
.PARAMETER KhongML
    Khong cai goi ML (torch, whisper, easyocr, open_clip: vai GB). Phan tich clip se khong co
    giong noi / chu tren hinh / tim canh bang vector.
.PARAMETER BoQuaCaiPhanMem
    Khong cai phan mem he thong (Python, uv, Node, pnpm, FFmpeg): chi dung cong cu da co.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\cai-dat.ps1 -ThuKho
#>
[CmdletBinding()]
param(
    [switch]$ThuKho,
    [switch]$DongY,
    [string]$KhoClip = "",
    [switch]$BoQuaKhoClip,
    [switch]$KhongML,
    [switch]$BoQuaCaiPhanMem
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = "1"
$goc = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $goc

function Say([string]$text, [string]$color = "White") { Write-Host $text -ForegroundColor $color }
function Step([string]$text) { Write-Host ""; Write-Host "=== $text ===" -ForegroundColor Cyan }

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = ($machine + ";" + $user)
}

function Test-Command([string]$name) {
    return [bool](Get-Command $name -ErrorAction SilentlyContinue)
}

function Ask-YesNo([string]$question) {
    if ($ThuKho) { Say ("[CHAY KHO] se hoi: " + $question) "DarkYellow"; return $false }
    if ($DongY) { Say ($question + " -> co (-DongY)"); return $true }
    $answer = Read-Host ($question + " [c/k]")
    return ($answer -match "^(c|co|y|yes)$")
}

# Chay 1 lenh; kiem ma thoat. Voi -ThuKho chi in lenh.
function Invoke-Step([string]$label, [string]$exe, [string[]]$arguments) {
    $shown = $exe + " " + ($arguments -join " ")
    if ($ThuKho) { Say ("[CHAY KHO] " + $label + ": " + $shown) "DarkYellow"; return }
    Say (">> " + $label + ": " + $shown) "Yellow"
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("Buoc that bai (ma " + $LASTEXITCODE + "): " + $shown)
    }
}

# ---------------------------------------------------------------- 1. cong cu he thong
Step "1/6 Kiem tra cong cu (Python 3.12, uv, Node LTS, pnpm, FFmpeg)"

$hasWinget = Test-Command "winget"
if ($ThuKho) { Say "Che do CHAY KHO: khong cai, khong ghi gi." "DarkYellow" }

function Test-Python312 {
    $saved = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if (Test-Command "py") {
            & py -3.12 --version 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { return $true }
        }
        if (Test-Command "python") {
            $version = (& python --version 2>&1 | Out-String)
            if ($version -match "Python 3\.12\.") { return $true }
        }
        return $false
    } finally {
        $ErrorActionPreference = $saved
    }
}

function Test-NodeLts {
    if (-not (Test-Command "node")) { return $false }
    $version = (& node --version) -replace "^v", ""
    $major = [int]($version.Split(".")[0])
    return ($major -ge 20)
}

function Install-Tool([string]$name, [string]$wingetId, [string]$fallbackExe, [string[]]$fallbackArgs) {
    if ($BoQuaCaiPhanMem) { Say ("Thieu " + $name + " (da chon -BoQuaCaiPhanMem, khong cai).") "Red"; return }
    if (-not (Ask-YesNo ("Thieu " + $name + ". Cai ngay?"))) {
        if (-not $ThuKho) { throw ("Can " + $name + " de tiep tuc. Cai thu cong roi chay lai.") }
        return
    }
    if ($hasWinget -and $wingetId) {
        Invoke-Step ("cai " + $name) "winget" @("install", "--id", $wingetId, "-e", "--accept-package-agreements", "--accept-source-agreements")
    } elseif ($fallbackExe) {
        Invoke-Step ("cai " + $name) $fallbackExe $fallbackArgs
    } else {
        throw ("Khong co winget de cai " + $name + ". Cai thu cong roi chay lai.")
    }
    if (-not $ThuKho) { Update-SessionPath }
}

$report = @()

if (Test-Command "uv") { Say "uv: co" "Green" } else {
    Say "uv: THIEU" "Red"; $report += "uv"
    Install-Tool "uv" "astral-sh.uv" "powershell" @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "irm https://astral.sh/uv/install.ps1 | iex")
    if (-not $ThuKho -and -not (Test-Command "uv")) {
        $uvHome = Join-Path $env:USERPROFILE ".local\bin"
        if (Test-Path (Join-Path $uvHome "uv.exe")) { $env:Path = $uvHome + ";" + $env:Path }
    }
}

if (Test-Python312) { Say "Python 3.12: co" "Green" } else {
    Say "Python 3.12: THIEU" "Red"; $report += "python3.12"
    if ($hasWinget) {
        Install-Tool "Python 3.12" "Python.Python.3.12" "" @()
    } elseif (Test-Command "uv") {
        Install-Tool "Python 3.12 (qua uv)" "" "uv" @("python", "install", "3.12")
    } else {
        Say "Khong co winget lan uv: uv se tu tai Python 3.12 o buoc uv sync." "DarkYellow"
    }
}

if (Test-NodeLts) { Say ("Node.js: co (" + (& node --version) + ")") "Green" } else {
    Say "Node.js LTS (>= 20): THIEU" "Red"; $report += "node"
    Install-Tool "Node.js LTS" "OpenJS.NodeJS.LTS" "" @()
}

if (Test-Command "pnpm") { Say "pnpm: co" "Green" } else {
    Say "pnpm: THIEU" "Red"; $report += "pnpm"
    if (Test-Command "npm") {
        Install-Tool "pnpm" "" "npm" @("install", "-g", "pnpm")
    } elseif (-not $ThuKho) {
        Say "Can Node.js (co npm) truoc khi cai pnpm; neu vua cai Node, mo cua so PowerShell moi roi chay lai." "Red"
    } else {
        Say "[CHAY KHO] sau khi co Node.js: npm install -g pnpm" "DarkYellow"
    }
}

if ((Test-Command "ffmpeg") -and (Test-Command "ffprobe")) { Say "FFmpeg + ffprobe: co" "Green" } else {
    Say "FFmpeg/ffprobe: THIEU" "Red"; $report += "ffmpeg"
    Install-Tool "FFmpeg" "Gyan.FFmpeg" "" @()
}

if ($report.Count -eq 0) { Say "Du cong cu. Khong can cai them." "Green" }

if (-not $ThuKho) {
    foreach ($tool in @("uv", "node", "pnpm", "ffmpeg", "ffprobe")) {
        if (-not (Test-Command $tool)) {
            throw ("Van thieu " + $tool + ". Mo cua so PowerShell MOI (de nhan PATH moi) roi chay lai scripts\cai-dat.ps1.")
        }
    }
}

# ---------------------------------------------------------------- 2. Python
Step "2/6 Thu vien Python (uv sync)"
$syncArgs = @("sync", "--inexact")
if (-not $KhongML) { $syncArgs += @("--extra", "ml") } else { Say "Bo qua goi ML (-KhongML)." "DarkYellow" }
Invoke-Step "cai thu vien Python" "uv" $syncArgs

# ---------------------------------------------------------------- 3. giao dien
Step "3/6 Giao dien web (pnpm install + build)"
Invoke-Step "cai thu vien web" "pnpm" @("--dir", "apps/web", "install", "--frozen-lockfile")
Invoke-Step "build giao dien" "pnpm" @("--dir", "apps/web", "build")

# ---------------------------------------------------------------- 4. .env + co so du lieu
Step "4/6 Cau hinh va co so du lieu moi (data\)"
$envFile = Join-Path $goc ".env"
if (Test-Path $envFile) {
    Say ".env da co: giu nguyen." "Green"
} elseif ($ThuKho) {
    Say "[CHAY KHO] se chep .env.example thanh .env" "DarkYellow"
} else {
    Copy-Item (Join-Path $goc ".env.example") $envFile
    Say "Da tao .env tu .env.example (khong co khoa bi mat; studio chi mo tren may nay)." "Green"
}
Invoke-Step "tao/cap nhat co so du lieu" "uv" @("run", "alembic", "-c", "apps/api/alembic.ini", "upgrade", "head")

# ---------------------------------------------------------------- 5. kien thuc
Step "5/6 Nap kien thuc Vi An (thuc don, thong tin quan, luat nha)"
Invoke-Step "nap kien thuc (chang base)" "uv" @("run", "python", "-m", "vian_studio.tools.import_vian_knowledge", "--stage", "base")

# ---------------------------------------------------------------- 6. noi kho clip
Step "6/6 NOI KHO CLIP CO SAN"
$thuMuc = $KhoClip
if ($BoQuaKhoClip) {
    Say "Bo qua noi kho clip (-BoQuaKhoClip). Noi sau: scripts\noi-kho-clip.ps1 -KhoClip <thu muc>" "DarkYellow"
} else {
    if ([string]::IsNullOrWhiteSpace($thuMuc)) {
        if ($ThuKho) {
            Say "[CHAY KHO] se hoi duong dan thu muc clip da loc (de trong = bo qua)." "DarkYellow"
        } else {
            Say "Neu may nay da co thu muc clip da loc (cac file mp4 cua quan), nhap duong dan de noi vao kho."
            Say "Studio chi DOC clip, khong sua, khong xoa file goc. De trong = bo qua."
            $thuMuc = (Read-Host "Duong dan thu muc clip").Trim().Trim('"')
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($thuMuc)) {
        if (-not (Test-Path -LiteralPath $thuMuc -PathType Container)) {
            Say ("Khong thay thu muc: " + $thuMuc + " (bo qua noi kho; chay lai scripts\noi-kho-clip.ps1 sau).") "Red"
        } else {
            Say "Nhap + phan tich clip: co the mat nhieu gio tuy so clip va may. In tien trinh moi 10 giay." "Yellow"
            $connectArgs = @("run", "python", "-m", "vian_studio.tools.connect_clips", "--folder", $thuMuc)
            if ($ThuKho) { $connectArgs += "--dry-run" }
            Invoke-Step "noi kho clip" "uv" $connectArgs
        }
    }
}

Write-Host ""
if ($ThuKho) {
    Say "CHAY KHO XONG: chua cai/ghi gi. Bo -ThuKho de cai that." "DarkYellow"
} else {
    Say "XONG. Khoi dong studio:  powershell -ExecutionPolicy Bypass -File scripts\chay.ps1" "Green"
    Say "Viet kich ban can Claude Code da dang nhap (chay 'claude' roi /login), dung goi dang ky, khong dung API key." "Green"
}
exit 0
