# Test suite for Windows launch scripts (PowerShell 5.1 compatible)
$ErrorActionPreference = "Continue"

$failedTests = @()
$passedTests = @()

function Run-ScriptTest {
    param(
        [string]$Name,
        [scriptblock]$TestBlock
    )
    Write-Host "[TEST] $Name ... " -NoNewline
    try {
        $result = & $TestBlock
        if ($result -eq $false) {
            Write-Host "FAILED" -ForegroundColor Red
            $script:failedTests += $Name
        } else {
            Write-Host "PASSED" -ForegroundColor Green
            $script:passedTests += $Name
        }
    } catch {
        Write-Host "ERROR: $_" -ForegroundColor Red
        $script:failedTests += $Name
    }
}

$repoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $repoRoot

# Test 1: start-local.ps1 -DryRun prints 127.0.0.1
Run-ScriptTest "start-local.ps1 -DryRun prints 127.0.0.1" {
    $scriptPath = Join-Path $repoRoot "scripts\start-local.ps1"
    if (-not (Test-Path $scriptPath)) {
        Write-Host "scripts\start-local.ps1 does not exist" -ForegroundColor Yellow
        return $false
    }
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Exit code was $LASTEXITCODE instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "127\.0\.0\.1") {
        Write-Host "Output did not contain 127.0.0.1: $output" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 4: No launch scripts contain firewall modification commands
Run-ScriptTest "No scripts contain firewall modification commands" {
    $scriptsDir = Join-Path $repoRoot "scripts"
    if (-not (Test-Path $scriptsDir)) {
        Write-Host "scripts directory does not exist" -ForegroundColor Yellow
        return $false
    }
    $psFiles = Get-ChildItem -Path $scriptsDir -Filter "*.ps1" -Recurse
    if ($psFiles.Count -eq 0) {
        Write-Host "No .ps1 files found in scripts directory" -ForegroundColor Yellow
        return $false
    }
    $firewallPatterns = "netsh|New-NetFirewallRule|Set-NetFirewallRule|Remove-NetFirewallRule|Enable-NetFirewallRule|Disable-NetFirewallRule"
    foreach ($file in $psFiles) {
        $content = Get-Content -Path $file.FullName -Raw
        if ($content -match $firewallPatterns) {
            Write-Host "File $($file.Name) contains forbidden firewall command: $Matches" -ForegroundColor Yellow
            return $false
        }
    }
    return $true
}

# Test 5: build.ps1 -DryRun prints commands without executing
Run-ScriptTest "build.ps1 -DryRun prints commands" {
    $scriptPath = Join-Path $repoRoot "scripts\build.ps1"
    if (-not (Test-Path $scriptPath)) {
        Write-Host "scripts\build.ps1 does not exist" -ForegroundColor Yellow
        return $false
    }
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host "build.ps1 -DryRun exit code was $LASTEXITCODE instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "uv sync" -or $output -notmatch "alembic" -or $output -notmatch "pnpm") {
        Write-Host "build.ps1 -DryRun output missing expected commands: $output" -ForegroundColor Yellow
        return $false
    }
    # Never an exact sync (it would uninstall the ml extra); lockfile respected.
    if ($output -notmatch "uv sync --inexact" -or $output -match "--extra") {
        Write-Host "build.ps1 default must be 'uv sync --inexact' without extras: $output" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "pnpm .*install --frozen-lockfile") {
        Write-Host "build.ps1 must run pnpm install --frozen-lockfile: $output" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 5b: build.ps1 -Extras are passed to uv sync as --extra flags (still inexact)
Run-ScriptTest "build.ps1 -Extras become --extra flags" {
    $scriptPath = Join-Path $repoRoot "scripts\build.ps1"
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun -Extras ml,other 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host "build.ps1 -Extras exit code was $LASTEXITCODE instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "uv sync --inexact --extra ml --extra other") {
        Write-Host "build.ps1 -Extras output wrong: $output" -ForegroundColor Yellow
        return $false
    }
    $bad = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun -Extras "ml&calc" 2>&1 | Out-String
    if ($LASTEXITCODE -eq 0) {
        Write-Host "build.ps1 accepted an unsafe extra name: $bad" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 5c: build.ps1 -WithMl runs uv sync --inexact --extra ml
Run-ScriptTest "build.ps1 -WithMl runs uv sync --inexact --extra ml" {
    $scriptPath = Join-Path $repoRoot "scripts\build.ps1"
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun -WithMl 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host "build.ps1 -WithMl exit code was $LASTEXITCODE instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "uv sync --inexact --extra ml") {
        Write-Host "build.ps1 -WithMl output did not contain 'uv sync --inexact --extra ml': $output" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 6: backup.ps1 -DryRun prints destination
Run-ScriptTest "backup.ps1 -DryRun prints destination" {
    $scriptPath = Join-Path $repoRoot "scripts\backup.ps1"
    if (-not (Test-Path $scriptPath)) {
        Write-Host "scripts\backup.ps1 does not exist" -ForegroundColor Yellow
        return $false
    }
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host "backup.ps1 -DryRun exit code was $LASTEXITCODE instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "backup" -and $output -notmatch "sqlite") {
        Write-Host "backup.ps1 -DryRun output missing backup info: $output" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 7: start-local.ps1 binds 127.0.0.1 even when VIAN_HOST says otherwise
Run-ScriptTest "start-local.ps1 binds only 127.0.0.1" {
    $scriptPath = Join-Path $repoRoot "scripts\start-local.ps1"
    if (-not (Test-Path $scriptPath)) {
        Write-Host "scripts\start-local.ps1 does not exist" -ForegroundColor Yellow
        return $false
    }
    $oldHost = $env:VIAN_HOST
    $env:VIAN_HOST = "0.0.0.0"
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    $code = $LASTEXITCODE
    $env:VIAN_HOST = $oldHost
    if ($code -ne 0) {
        Write-Host "start-local.ps1 -DryRun exit code was $code instead of 0" -ForegroundColor Yellow
        return $false
    }
    if ($output -notmatch "--host 127\.0\.0\.1 " -or $output -match "0\.0\.0\.0") {
        Write-Host "start-local.ps1 must bind 127.0.0.1 only. Output: $output" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 8: there is no network launcher, and start-local.ps1 uses taskkill /T to stop the tree
Run-ScriptTest "no LAN launcher; start-local.ps1 uses taskkill /T" {
    $localScript = Join-Path $repoRoot "scripts\start-local.ps1"
    if (Test-Path (Join-Path $repoRoot "scripts\start-lan.ps1")) {
        Write-Host "scripts\start-lan.ps1 must not exist: the studio only answers this computer" -ForegroundColor Yellow
        return $false
    }
    $binds = Get-ChildItem -Path (Join-Path $repoRoot "scripts") -Filter "*.ps1" -Recurse |
        Where-Object { (Get-Content -Path $_.FullName -Raw) -match "0\.0\.0\.0" }
    if ($binds) {
        Write-Host "a script mentions 0.0.0.0: $($binds.Name -join ', ')" -ForegroundColor Yellow
        return $false
    }
    if (-not (Test-Path $localScript)) {
        Write-Host "scripts\start-local.ps1 is missing" -ForegroundColor Yellow
        return $false
    }
    $localContent = Get-Content -Path $localScript -Raw
    if ($localContent -notmatch "taskkill.*/[tT]") {
        Write-Host "start-local.ps1 does not use taskkill with /T" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 9: backup.ps1 reads VIAN_DATABASE_URL and supports sqlite:///
Run-ScriptTest "backup.ps1 resolves VIAN_DATABASE_URL and rejects non-sqlite" {
    $scriptPath = Join-Path $repoRoot "scripts\backup.ps1"
    if (-not (Test-Path $scriptPath)) {
        Write-Host "scripts\backup.ps1 does not exist" -ForegroundColor Yellow
        return $false
    }
    # Test valid custom sqlite URL
    $oldUrl = $env:VIAN_DATABASE_URL
    $env:VIAN_DATABASE_URL = "sqlite:///./custom_data/custom.db"
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    $code = $LASTEXITCODE
    $env:VIAN_DATABASE_URL = $oldUrl
    if ($code -ne 0 -or $output -notmatch "custom\.db") {
        Write-Host "backup.ps1 did not resolve custom sqlite database URL: $output" -ForegroundColor Yellow
        return $false
    }
    # Test invalid non-sqlite URL
    $env:VIAN_DATABASE_URL = "postgresql://user:pass@localhost/db"
    $outputErr = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    $errCode = $LASTEXITCODE
    $env:VIAN_DATABASE_URL = $oldUrl
    if ($errCode -eq 0) {
        Write-Host "backup.ps1 should exit non-zero for non-sqlite database URL, but got 0. Output: $outputErr" -ForegroundColor Yellow
        return $false
    }
    return $true
}

# Test 11: backup.ps1 passes paths to Python as arguments (quote and Vietnamese letters in a path)
Run-ScriptTest "backup.ps1 backs up a database whose path contains a quote and accents" {
    $scriptPath = Join-Path $repoRoot "scripts\backup.ps1"
    $python = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) { $python = (Get-Command python -ErrorAction SilentlyContinue).Source }
    if (-not $python) {
        Write-Host "No python available for the backup test" -ForegroundColor Yellow
        return $false
    }
    $work = Join-Path ([System.IO.Path]::GetTempPath()) ("vian-backup-test-" + [guid]::NewGuid().ToString("N"))
    $dataDir = Join-Path $work ("D" + [char]0x1EF1 + " 'An' data")
    New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
    $dbFile = Join-Path $dataDir "vian.db"
    & $python -c "import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute('create table t (x)'); c.execute('insert into t values (7)'); c.commit(); c.close()" $dbFile
    $oldUrl = $env:VIAN_DATABASE_URL
    $oldRoot = $env:VIAN_BACKUP_ROOT
    $oldPy = $env:VIAN_BACKUP_PYTHON
    $env:VIAN_DATABASE_URL = "sqlite:///" + $dbFile.Replace("\", "/")
    $env:VIAN_BACKUP_ROOT = Join-Path $work "backups"
    $env:VIAN_BACKUP_PYTHON = $python
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath 2>&1 | Out-String
    $code = $LASTEXITCODE
    $env:VIAN_DATABASE_URL = $oldUrl
    $env:VIAN_BACKUP_ROOT = $oldRoot
    $env:VIAN_BACKUP_PYTHON = $oldPy
    $ok = $true
    $copy = Get-ChildItem -Path (Join-Path $work "backups") -Filter "vian.db" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($code -ne 0 -or -not $copy) {
        Write-Host "backup.ps1 failed (exit $code): $output" -ForegroundColor Yellow
        $ok = $false
    } else {
        $rows = & $python -c "import sqlite3, sys; print(sqlite3.connect(sys.argv[1]).execute('select x from t').fetchone()[0])" $copy.FullName
        if ("$rows".Trim() -ne "7") {
            Write-Host "backup copy has wrong content: $rows" -ForegroundColor Yellow
            $ok = $false
        }
    }
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
    return $ok
}

# Test 12: backup.ps1 also copies approved exports, music, voice, TTS and menu snapshots (never secrets)
Run-ScriptTest "backup.ps1 backs up approved media, music, voice and menu snapshots but not secrets" {
    $scriptPath = Join-Path $repoRoot "scripts\backup.ps1"
    $python = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) { $python = (Get-Command python -ErrorAction SilentlyContinue).Source }
    if (-not $python) {
        Write-Host "No python available for the backup test" -ForegroundColor Yellow
        return $false
    }
    $work = Join-Path ([System.IO.Path]::GetTempPath()) ("vian-backup-media-" + [guid]::NewGuid().ToString("N"))
    $dataDir = Join-Path $work ("D" + [char]0x1EF1 + " 'An' data")
    $accent = "exports\approved\M" + [char]0x00F3 + "n.mp4"
    $files = @{
        "exports\approved\r1.mp4" = "approved-video"
        "music\m1\track.mp3" = "music-track"
        "tts\t1\voice.wav" = "tts-audio"
        "inbox\voice\sample.wav" = "voice-sample"
        "inbox\voiceover\tl1\rec.wav" = "owner-recording"
        "brand\snapshots\s1\menu.json" = "menu-snapshot"
        "auth\session-state.json" = "SECRET-SESSION"
        "renders\r9\draft.mp4" = "derived-draft"
    }
    $files[$accent] = "accent-name"
    foreach ($rel in $files.Keys) {
        $full = Join-Path $dataDir $rel
        New-Item -ItemType Directory -Path (Split-Path $full) -Force | Out-Null
        [System.IO.File]::WriteAllText($full, $files[$rel])
    }
    $dbFile = Join-Path $dataDir "vian.db"
    & $python -c "import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute('create table t (x)'); c.commit(); c.close()" $dbFile
    $names = "VIAN_DATABASE_URL", "VIAN_DATA_ROOT", "VIAN_BACKUP_ROOT", "VIAN_BACKUP_PYTHON"
    $old = @{}
    foreach ($n in $names) { $old[$n] = [Environment]::GetEnvironmentVariable($n) }
    $env:VIAN_DATABASE_URL = "sqlite:///" + $dbFile.Replace("\", "/")
    $env:VIAN_DATA_ROOT = $dataDir
    $env:VIAN_BACKUP_ROOT = Join-Path $work "backups"
    $env:VIAN_BACKUP_PYTHON = $python
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath 2>&1 | Out-String
    $code = $LASTEXITCODE
    foreach ($n in $names) { [Environment]::SetEnvironmentVariable($n, $old[$n]) }
    $ok = $true
    $backupDir = Get-ChildItem -Path (Join-Path $work "backups") -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($code -ne 0 -or -not $backupDir) {
        Write-Host "backup.ps1 failed (exit $code): $output" -ForegroundColor Yellow
        $ok = $false
    } else {
        $expected = @("exports\approved\r1.mp4", "music\m1\track.mp3", "tts\t1\voice.wav", "inbox\voice\sample.wav", "inbox\voiceover\tl1\rec.wav", "brand\snapshots\s1\menu.json", $accent)
        foreach ($rel in $expected) {
            $copy = Join-Path (Join-Path $backupDir.FullName "files") $rel
            if (-not (Test-Path -LiteralPath $copy)) {
                Write-Host "missing from backup: $rel" -ForegroundColor Yellow
                $ok = $false
            } elseif ([System.IO.File]::ReadAllText($copy) -ne $files[$rel]) {
                Write-Host "wrong content in backup: $rel" -ForegroundColor Yellow
                $ok = $false
            }
        }
        $leaked = Get-ChildItem -Path $backupDir.FullName -Recurse -File | Where-Object { $_.Name -in @("session-state.json", ".env", "draft.mp4") }
        if ($leaked) {
            Write-Host "backup contains files that must be excluded: $($leaked.FullName -join ', ')" -ForegroundColor Yellow
            $ok = $false
        }
        $manifest = Get-Content -Raw -Path (Join-Path $backupDir.FullName "manifest.txt")
        if ($manifest -match "NOT included" -or $manifest -notmatch "exports/approved") {
            Write-Host "manifest does not describe the real scope: $manifest" -ForegroundColor Yellow
            $ok = $false
        }
    }
    Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
    return $ok
}

# Test 13: backup.ps1 -DryRun lists the scope and by default writes outside data/
Run-ScriptTest "backup.ps1 -DryRun lists scope and defaults outside data/" {
    $scriptPath = Join-Path $repoRoot "scripts\backup.ps1"
    $names = "VIAN_DATABASE_URL", "VIAN_DATA_ROOT", "VIAN_BACKUP_ROOT"
    $old = @{}
    foreach ($n in $names) { $old[$n] = [Environment]::GetEnvironmentVariable($n); [Environment]::SetEnvironmentVariable($n, $null) }
    $output = & powershell -NoProfile -ExecutionPolicy Bypass -File $scriptPath -DryRun 2>&1 | Out-String
    $code = $LASTEXITCODE
    foreach ($n in $names) { [Environment]::SetEnvironmentVariable($n, $old[$n]) }
    $ok = $true
    if ($code -ne 0) { Write-Host "exit $code : $output" -ForegroundColor Yellow; $ok = $false }
    foreach ($needle in @("exports/approved", "music", "inbox/voice", "inbox/voiceover", "tts", "brand")) {
        if ($output -notmatch [regex]::Escape($needle)) {
            Write-Host "dry run does not list $needle" -ForegroundColor Yellow
            $ok = $false
        }
    }
    $line = ($output -split "`n" | Where-Object { $_ -match "Backup Root:" } | Select-Object -First 1)
    $dataPrefix = (Join-Path $repoRoot "data")
    if (-not $line -or $line -match [regex]::Escape($dataPrefix)) {
        Write-Host "default backup root is inside data/: $line" -ForegroundColor Yellow
        $ok = $false
    }
    return $ok
}

Write-Host ""
Write-Host "=================== SUMMARY ==================="
Write-Host "Passed: $($passedTests.Count), Failed: $($failedTests.Count)"
if ($failedTests.Count -gt 0) {
    Write-Host "Failed test cases:" -ForegroundColor Red
    foreach ($f in $failedTests) {
        Write-Host " - $f" -ForegroundColor Red
    }
    exit 1
} else {
    Write-Host "All tests passed successfully!" -ForegroundColor Green
    exit 0
}
