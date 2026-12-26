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
    # Stage PyInstaller --onedir output:
    #   dist/caelus-daemon -> desktop/src-tauri/caelus-daemon
    # Tauri v2 bundles it into $INSTDIR\caelus-daemon\ (next to caelus-desktop.exe),
    # matching find_valid_daemon_candidates() in desktop/src-tauri/src/lib.rs.
    $DaemonDist = Join-Path $RepoRoot "dist\caelus-daemon"
    if (-not (Test-Path $DaemonDist)) {
        throw "Expected PyInstaller output not found at '$DaemonDist'."
    }
    $DaemonStage = Join-Path $RepoRoot "desktop\src-tauri\caelus-daemon"
    if (Test-Path $DaemonStage) { Remove-Item -Recurse -Force $DaemonStage }
    Copy-Item -Recurse -Force $DaemonDist $DaemonStage
}

Write-Host "[3/4] Building Tauri NSIS installer..." -ForegroundColor Cyan
if (-not $DryRun -and -not $SkipTauri) {
    # Inject bundle.resources map at release-build time so clean checkouts without
    # the gitignored desktop/src-tauri/caelus-daemon dir still pass `cargo test`
    # (tauri-build 2.7.4 / tauri-utils 2.10.2 error on missing paths and empty globs).
    # Maps desktop/src-tauri/caelus-daemon -> $INSTDIR\caelus-daemon\ preserving _internal/.
    $DaemonStage = Join-Path $RepoRoot "desktop\src-tauri\caelus-daemon"
    if (-not (Test-Path (Join-Path $DaemonStage "caelus-daemon.exe"))) {
        throw "Staged daemon sidecar not found at '$DaemonStage\caelus-daemon.exe'. Run without -SkipPyInstaller first."
    }
    $TauriOverride = Join-Path $env:TEMP ("caelus-tauri-resources-{0}.json" -f [guid]::NewGuid().ToString("N"))
    [System.IO.File]::WriteAllText($TauriOverride, '{"bundle":{"resources":{"caelus-daemon":"caelus-daemon"}}}')
    Push-Location (Join-Path $RepoRoot "desktop")
    try {
        npx tauri build --bundles nsis --config $TauriOverride
        if ($LASTEXITCODE -ne 0) { throw "Tauri NSIS build failed." }
    } finally {
        Pop-Location
        Remove-Item -Path $TauriOverride -Force -ErrorAction SilentlyContinue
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
