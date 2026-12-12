<#
.SYNOPSIS
    Builds the self-contained CAELUS v1.0.0 Windows 11 Desktop & CLI Release.

.DESCRIPTION
    1. Builds the Vite + React desktop frontend (`npm run build`)
    2. Builds `caelus-daemon` (--onedir) and `caelus.exe` CLI via PyInstaller (`caelus.spec`)
    3. Stages `dist/caelus-daemon` into `desktop/src-tauri/caelus-daemon`
    4. Builds the Tauri v2 NSIS installer (`cargo tauri build`)
    5. Optionally signs the installer when `$env:CAELUS_SIGN_CERT` is configured
#>
param(
    [switch]$DryRun,
    [switch]$SkipPyInstaller,
    [switch]$SkipTauri
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "[1/4] Building desktop frontend (tsc && vite build)..." -ForegroundColor Cyan
if (-not $DryRun) {
    Push-Location (Join-Path $RepoRoot "desktop")
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    Pop-Location
}

Write-Host "[2/4] Building PyInstaller daemon sidecar (caelus.spec)..." -ForegroundColor Cyan
if (-not $DryRun -and -not $SkipPyInstaller) {
    py -3.12 -m PyInstaller --noconfirm caelus.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    $DaemonDist = Join-Path $RepoRoot "dist\caelus-daemon"
    $DaemonStage = Join-Path $RepoRoot "desktop\src-tauri\caelus-daemon"
    if (Test-Path $DaemonStage) { Remove-Item -Recurse -Force $DaemonStage }
    if (Test-Path $DaemonDist) { Copy-Item -Recurse -Force $DaemonDist $DaemonStage }
}

Write-Host "[3/4] Building Tauri NSIS installer..." -ForegroundColor Cyan
if (-not $DryRun -and -not $SkipTauri) {
    Push-Location (Join-Path $RepoRoot "desktop")
    npx tauri build --bundles nsis
    if ($LASTEXITCODE -ne 0) { throw "Tauri NSIS build failed." }
    Pop-Location
}

Write-Host "[4/4] Authenticode signing check..." -ForegroundColor Cyan
if ($env:CAELUS_SIGN_CERT -and -not $DryRun) {
    $SetupExe = Get-ChildItem (Join-Path $RepoRoot "desktop\src-tauri\target\release\bundle\nsis\*.exe") | Select-Object -First 1
    if ($SetupExe) {
        signtool.exe sign /f $env:CAELUS_SIGN_CERT /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $SetupExe.FullName
        if ($LASTEXITCODE -ne 0) { throw "signtool signing failed." }
    }
} else {
    Write-Host "  Skipped (CAELUS_SIGN_CERT not set)." -ForegroundColor DarkGray
}

Write-Host "CAELUS v1.0.0 release pipeline complete." -ForegroundColor Green
