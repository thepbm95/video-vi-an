<#
.SYNOPSIS
    Noi kho clip co san vao Vi An Studio (nhap + phan tich + khop nhan mon).
.PARAMETER KhoClip
    Thu muc chua clip da loc (quet ca thu muc con). Bat buoc.
.PARAMETER ThuKho
    Chi liet ke clip se nhap, khong ghi gi.
.PARAMETER KhongPhanTich
    Chi xep hang nhap, khong chay worker phan tich ngay.
.PARAMETER Gioi
    Chi nhap N clip dau (de thu).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$KhoClip,
    [switch]$ThuKho,
    [switch]$KhongPhanTich,
    [int]$Gioi = 0
)
$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
$env:PYTHONUTF8 = "1"
$goc = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $goc
if (-not (Test-Path -LiteralPath $KhoClip -PathType Container)) {
    Write-Host ("Khong thay thu muc: " + $KhoClip) -ForegroundColor Red
    exit 2
}
$arguments = @("run", "python", "-m", "vian_studio.tools.connect_clips", "--folder", $KhoClip)
if ($ThuKho) { $arguments += "--dry-run" }
if ($KhongPhanTich) { $arguments += "--no-analyze" }
if ($Gioi -gt 0) { $arguments += @("--limit", [string]$Gioi) }
Write-Host (">> uv " + ($arguments -join " ")) -ForegroundColor Yellow
& uv @arguments
exit $LASTEXITCODE
