[CmdletBinding()]
param(
    [ValidateSet('Check', 'Deploy', 'Test', 'InstallAddOns', 'PushOnly')]
    [string]$Action = 'Check',
    [string]$AdbPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProjectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$RemoteRoot = '/sdcard/saz/SocialAI-Zero'

function Find-Adb {
    if ($AdbPath) {
        if (-not (Test-Path -LiteralPath $AdbPath -PathType Leaf)) { throw "adb not found: $AdbPath" }
        return [IO.Path]::GetFullPath($AdbPath)
    }
    $command = Get-Command adb -ErrorAction SilentlyContinue
    $candidates = @()
    if ($command) { $candidates += $command.Source }
    if ($env:ANDROID_HOME) { $candidates += Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe' }
    if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe' }
    if ($env:TEMP) { $candidates += Join-Path $env:TEMP 'saz-android-platform-tools\platform-tools\adb.exe' }
    $found = @($candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -Unique)
    if (-not $found) { throw 'Android platform-tools not found. Install Google platform-tools or pass -AdbPath.' }
    return $found[0]
}

$script:Adb = Find-Adb

function Invoke-Adb {
    param([string[]]$Arguments)
    & $script:Adb @Arguments
    if ($LASTEXITCODE -ne 0) { throw "adb $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

function Assert-Device {
    $state = (& $script:Adb get-state 2>$null) -join ''
    if ($LASTEXITCODE -ne 0 -or $state.Trim() -ne 'device') {
        throw 'No authorized single Android device. Unlock the phone, accept USB debugging, and check adb devices.'
    }
    $abi = (& $script:Adb shell getprop ro.product.cpu.abi) -join ''
    if ($abi.Trim() -ne 'arm64-v8a') { throw "Unsupported CPU architecture: $abi" }
}

function Show-Check {
    Assert-Device
    "ADB: $script:Adb"
    foreach ($prop in @('ro.product.manufacturer', 'ro.product.model', 'ro.build.version.release', 'ro.build.version.sdk', 'ro.product.cpu.abi')) {
        $value = (& $script:Adb shell getprop $prop) -join ''
        "${prop}: $value"
    }
    '--- memory ---'
    Invoke-Adb @('shell', "grep -E 'MemTotal|MemAvailable|SwapTotal' /proc/meminfo")
    '--- storage ---'
    Invoke-Adb @('shell', 'df -h /data /sdcard')
    '--- apps ---'
    foreach ($package in @(
        'com.termux', 'com.termux.api', 'com.termux.tasker', 'com.termux.boot',
        'net.dinglisch.android.taskerm', 'moe.shizuku.privileged.api',
        'org.autojs.autoxjs.v6', 'com.twitter.android', 'com.google.android.youtube',
        'com.facebook.pages.app'
    )) {
        $path = & $script:Adb shell pm path $package 2>$null
        "${package}: $(if ($path) { 'INSTALLED' } else { 'MISSING' })"
    }
}

function Install-AddOns {
    Assert-Device
    $apps = @(
        @{ Package = 'com.termux.api'; Url = 'https://f-droid.org/repo/com.termux.api_1002.apk' },
        @{ Package = 'com.termux.tasker'; Url = 'https://f-droid.org/repo/com.termux.tasker_1002.apk' }
    )
    $downloadDir = Join-Path $env:TEMP 'saz-fdroid-addons'
    New-Item -ItemType Directory -Path $downloadDir -Force | Out-Null
    foreach ($app in $apps) {
        if (& $script:Adb shell pm path $app.Package 2>$null) {
            "$($app.Package): already installed"
            continue
        }
        $apk = Join-Path $downloadDir ($app.Package + '.apk')
        "Downloading official F-Droid package $($app.Package)"
        Invoke-WebRequest -UseBasicParsing -Uri $app.Url -OutFile $apk
        & $script:Adb install -r $apk
        if ($LASTEXITCODE -ne 0) {
            throw "Could not install $($app.Package). Confirm Termux and add-ons use the same F-Droid signing key."
        }
    }
    Show-Check
}

function Get-SourceFiles {
    Get-ChildItem -LiteralPath $ProjectRoot -Recurse -Force -File | Where-Object {
        $relative = $_.FullName.Substring($ProjectRoot.Length).TrimStart('\')
        if ($relative -match '(^|\\)(node_modules|build|out|logs|models|output|venv|\.venv|__pycache__|\.git|backups|tmp|session-data|cookies|browser-profile|chrome-profile|\.probe_evidence[^\\]*)(\\|$)') { return $false }
        if ($_.Name -ieq '.env' -or ($_.Name -like '.env.*' -and $_.Name -ine '.env.example')) { return $false }
        if ($_.Extension -in @('.pyc', '.pem', '.key')) { return $false }
        if ($relative -match '^video_studio\\public\\(audio\\|hero\.|broll\.mp4$|avatar\.jpg$)') { return $false }
        if ($relative -match '^video_studio\\voice\\.*\.(wav|onnx|onnx\.json)$') { return $false }
        return $true
    }
}

function Push-Source {
    Assert-Device
    $files = @(Get-SourceFiles)
    "Deploying $($files.Count) first-party files; credentials and generated assets are excluded."
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($ProjectRoot.Length).TrimStart('\')
        $remoteRelative = $relative.Replace('\', '/')
        $remoteDirectory = [IO.Path]::GetDirectoryName($remoteRelative)
        if ($remoteDirectory) {
            $remoteDirectory = $remoteDirectory.Replace('\', '/')
            Invoke-Adb @('shell', "mkdir -p '$RemoteRoot/$remoteDirectory'")
        }
        Invoke-Adb @('push', $file.FullName, "$RemoteRoot/$remoteRelative")
    }
}

function Write-UnixFile {
    param([string]$Path, [string]$Content)
    [IO.File]::WriteAllText($Path, ($Content -replace "`r`n", "`n"), (New-Object Text.UTF8Encoding($false)))
}

function Invoke-PhoneChecks {
    param([bool]$Deploy)
    Assert-Device
    $id = [DateTime]::UtcNow.ToString('yyyyMMddHHmmss')
    $remoteBase = "/sdcard/Download/saz_redmi_$id"
    $remoteOuter = "$remoteBase-outer.sh"
    $remoteInner = "$remoteBase-inner.sh"
    $result = "$remoteBase-result.txt"
    $marker = "$remoteBase-done"
    $outer = Join-Path $env:TEMP "$id-saz-outer.sh"
    $inner = Join-Path $env:TEMP "$id-saz-inner.sh"

    $sync = ''
    if ($Deploy) {
        $sync = @'
echo '=== synchronize first-party studio source ==='
SRC=/saz_project/video_studio
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-/root/video_studio}"
DEST="$VIDEO_STUDIO_HOME"
mkdir -p "$DEST"
ARCHIVE=$(mktemp)
trap 'rm -f "$ARCHIVE"' EXIT
tar --exclude='./.env' --exclude='./.git' --exclude='./node_modules' \
    --exclude='./build' --exclude='./out' --exclude='./logs' \
    --exclude='./scripts/__pycache__' --exclude='./public/audio' \
    --exclude='./public/hero.*' --exclude='./public/broll.mp4' \
    --exclude='./public/avatar.jpg' --exclude='./voice/*.wav' \
    --exclude='./voice/*.onnx' --exclude='./voice/*.onnx.json' \
    -C "$SRC" -cf "$ARCHIVE" .
tar -C "$DEST" -xf "$ARCHIVE"
rm -f "$ARCHIVE"
trap - EXIT
cd "$DEST"
chmod 700 scripts/*.sh scripts/*.py
'@
    }

    $innerText = @'
#!/bin/sh
set -eu
export PATH="${VIDEO_STUDIO_VENV:-$HOME/venv}/bin:$PATH"
__SYNC__
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-/root/video_studio}"
cd "$VIDEO_STUDIO_HOME"
echo '=== shell syntax ==='
for script in scripts/*.sh; do bash -n "$script"; done
echo '=== offline Python self-test ==='
PYTHONDONTWRITEBYTECODE=1 python3 scripts/selftest.py
echo '=== Python syntax ==='
python3 -m py_compile scripts/prepare_assets.py scripts/benchmark_report.py scripts/selftest.py
echo '=== TypeScript ==='
node node_modules/typescript/bin/tsc --noEmit
echo 'ALL_PHONE_CHECKS_PASSED'
'@
    $innerText = $innerText.Replace('__SYNC__', $sync)

    # Do not install Termux:Tasker hooks; supervisor.py owns persistent scheduling.
    $installLauncher = ''
    $outerText = @'
#!/data/data/com.termux/files/usr/bin/sh
rm -f '__RESULT__' '__MARKER__'
proot-distro login debian --shared-tmp \
  --bind /sdcard/Download:/sdcard/Download \
  --bind /sdcard/saz/SocialAI-Zero:/saz_project \
  -- /bin/sh '__INNER__' > '__RESULT__' 2>&1
rc=$?
__INSTALL_LAUNCHER__
echo "OVERALL_EXIT=$rc" >> '__RESULT__'
echo done > '__MARKER__'
'@
    $outerText = $outerText.Replace('__RESULT__', $result).Replace('__MARKER__', $marker).Replace('__INNER__', $remoteInner).Replace('__INSTALL_LAUNCHER__', $installLauncher)
    Write-UnixFile -Path $outer -Content $outerText
    Write-UnixFile -Path $inner -Content $innerText

    try {
        Invoke-Adb @('shell', "rm -f '$result' '$marker'")
        Invoke-Adb @('push', $outer, $remoteOuter)
        Invoke-Adb @('push', $inner, $remoteInner)
        Invoke-Adb @('shell', 'am', 'start', '-n', 'com.termux/.app.TermuxActivity')
        Start-Sleep -Seconds 2
        Invoke-Adb @('shell', 'input', 'text', "sh%s$remoteOuter")
        Invoke-Adb @('shell', 'input', 'keyevent', '66')

        $ready = $false
        for ($attempt = 0; $attempt -lt 100; $attempt++) {
            Start-Sleep -Seconds 3
            $probe = (& $script:Adb shell "if [ -f '$marker' ]; then echo yes; fi") -join ''
            if ($probe.Trim() -eq 'yes') { $ready = $true; break }
        }
        if (& $script:Adb shell "if [ -f '$result' ]; then echo yes; fi") {
            Invoke-Adb @('shell', 'cat', $result)
        }
        if (-not $ready) {
            throw 'Phone command timed out. Keep the phone unlocked at a Termux shell prompt; no render was started by this helper.'
        }
        $report = (& $script:Adb shell cat $result) -join "`n"
        if ($report -notmatch 'OVERALL_EXIT=0' -or $report -notmatch 'ALL_PHONE_CHECKS_PASSED') {
            throw 'One or more phone-side checks failed; see the output above.'
        }
        'Phone deployment/checks completed successfully.'
    }
    finally {
        & $script:Adb shell "rm -f '$remoteOuter' '$remoteInner' '$result' '$marker'" 2>$null
        Remove-Item -LiteralPath $outer, $inner -Force -ErrorAction SilentlyContinue
    }
}

switch ($Action) {
    'Check' { Show-Check }
    'InstallAddOns' { Install-AddOns }
    'PushOnly' { Push-Source }
    'Deploy' {
        Push-Source
        Invoke-PhoneChecks -Deploy $true
    }
    'Test' { Invoke-PhoneChecks -Deploy $false }
}
