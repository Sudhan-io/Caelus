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
    [switch]$SkipTauri,
    [switch]$VerifyBundle
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

# Sidecar binaries the NSIS bundle expects (see bundle.externalBin in
# desktop/src-tauri/tauri.conf.json plus the staged daemon directory).
$BundleSidecars = @(
    "desktop\src-tauri\binaries\rg-x86_64-pc-windows-msvc.exe",
    "desktop\src-tauri\binaries\caelus-sandbox-x86_64-pc-windows-msvc.exe",
    "desktop\src-tauri\caelus-daemon\caelus-daemon.exe"
)

function Test-BundleSidecars {
    $missing = @()
    foreach ($relative in $BundleSidecars) {
        $full = Join-Path $RepoRoot $relative
        if (Test-Path $full) {
            Write-Host "  OK      $relative" -ForegroundColor DarkGray
        } else {
            Write-Host "  MISSING $relative" -ForegroundColor Red
            $missing += $relative
        }
    }
    if ($missing.Count -gt 0) {
        throw "Bundle verification failed: missing sidecar(s): $($missing -join ', '). Build/stage them before packaging (see scripts/build_release.ps1 steps 2-3)."
    }
    Write-Host "  All bundle sidecars present." -ForegroundColor Green
}

Write-Host "[1/4] Building desktop frontend (tsc && vite build)..." -ForegroundColor Cyan
if (-not $DryRun) {
    Push-Location (Join-Path $RepoRoot "desktop")
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }
    } finally {
        Pop-Location
    }
}

Write-Host "[2/4] Building PyInstaller daemon sidecar (caelus.spec)..." -ForegroundColor Cyan
if (-not $DryRun -and -not $SkipPyInstaller) {
    $SpecPath = Join-Path $RepoRoot "caelus.spec"
    if (-not (Test-Path $SpecPath)) {
        throw "PyInstaller spec file not found at '$SpecPath'."
    }
    $VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path $VenvPy) {
        & $VenvPy -m PyInstaller --noconfirm $SpecPath
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        py -3 -m PyInstaller --noconfirm $SpecPath
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        python -m PyInstaller --noconfirm $SpecPath
    } else {
        throw "No Python interpreter found (.venv\Scripts\python.exe, py, or python)."
    }
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    $DaemonDist = Join-Path $RepoRoot "dist\caelus-daemon"
    if (-not (Test-Path $DaemonDist)) {
        throw "Expected PyInstaller output not found at '$DaemonDist'."
    }
    $DaemonStage = Join-Path $RepoRoot "desktop\src-tauri\caelus-daemon"
    if (Test-Path $DaemonStage) { Remove-Item -Recurse -Force $DaemonStage }
    Copy-Item -Recurse -Force $DaemonDist $DaemonStage
}

if ($DryRun) {
    Write-Host "[verify] Planned bundle sidecar checks (-VerifyBundle):" -ForegroundColor Cyan
    foreach ($relative in $BundleSidecars) {
        Write-Host "  would check: $(Join-Path $RepoRoot $relative)" -ForegroundColor DarkGray
    }
} elseif ($VerifyBundle) {
    Write-Host "[verify] Checking bundle sidecars..." -ForegroundColor Cyan
    Test-BundleSidecars
}

Write-Host "[3/4] Building Tauri NSIS installer..." -ForegroundColor Cyan
if (-not $DryRun -and -not $SkipTauri) {
    Push-Location (Join-Path $RepoRoot "desktop")
    try {
        npx tauri build --bundles nsis
        if ($LASTEXITCODE -ne 0) { throw "Tauri NSIS build failed." }
    } finally {
        Pop-Location
    }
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
