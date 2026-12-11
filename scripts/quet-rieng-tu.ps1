<#
.SYNOPSIS
    Quet rieng tu toan goi (goi scripts\quet-rieng-tu.py). Thoat khac 0 neu con muc trung.
.PARAMETER TenCanChe
    Tep NGOAI goi: moi dong 1 ten da biet phai che (khong commit vao goi).
.PARAMETER ThemTen
    Ten tai khoan can chan them (khong in ra).
#>
[CmdletBinding()]
param([string[]]$ThemTen = @(), [string]$TenCanChe = "")
$ErrorActionPreference = "Stop"
$goc = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$arguments = @("-I", (Join-Path $PSScriptRoot "quet-rieng-tu.py"), "--goc", $goc)
if ($ThemTen.Count -gt 0) { $arguments += "--them-ten"; $arguments += $ThemTen }
if ($TenCanChe) { $arguments += "--ten-can-che"; $arguments += $TenCanChe }
$python = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "py" }
& $python @arguments
exit $LASTEXITCODE
