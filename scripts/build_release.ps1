<#
.SYNOPSIS
    Builds the self-contained CAELUS v1.1.0 Windows 11 Desktop & CLI Release.

.DESCRIPTION
    1. Builds the Vite + React desktop frontend (`npm run build`)
    2. Builds `caelus-daemon` (--onedir) and `caelus.exe` CLI (--onefile) via PyInstaller (`caelus.spec`)
    3. Stages `dist/caelus-daemon` and `dist/caelus.exe` into `desktop/src-tauri/`
    4. Verifies required sidecars (`bundle.externalBin` + staged daemon + `caelus.exe`),
       injects `bundle.resources`, and builds the Tauri v2 NSIS installer (`npx tauri build --bundles nsis`)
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

# Returns the sidecar and CLI paths the NSIS bundle expects: every `bundle.externalBin`
# entry (suffixed with the target triple, as Tauri requires), the staged daemon, and `caelus.exe`.
function Get-ExpectedBundleArtifacts {
    param(
        [string]$Root,
        [string]$TargetTriple = "x86_64-pc-windows-msvc"
    )
    $TauriDir = Join-Path $Root "desktop\src-tauri"
    $Conf = Get-Content -Raw (Join-Path $TauriDir "tauri.conf.json") | ConvertFrom-Json
    $Paths = @()
    foreach ($Bin in @($Conf.bundle.externalBin)) {
        if (-not [string]::IsNullOrWhiteSpace([string]$Bin)) {
            $Paths += Join-Path $TauriDir ("{0}-{1}.exe" -f ($Bin -replace "/", "\"), $TargetTriple)
        }
    }
    $Paths += Join-Path $TauriDir "caelus-daemon\caelus-daemon.exe"
    $Paths += Join-Path $TauriDir "caelus.exe"
    return $Paths
}

# Throws a single error listing every missing sidecar so the build fails before bundling.
function Test-BundleArtifacts {
    param([string[]]$Paths)
    $Missing = @($Paths | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
    if ($Missing.Count -gt 0) {
        $List = ($Missing | ForEach-Object { "  - $_" }) -join "`n"
        throw "Bundle verification failed; missing sidecar(s):`n$List"
    }
    Write-Host "  All $($Paths.Count) sidecar(s) present." -ForegroundColor DarkGray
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
    # Stage standalone --onefile CLI binary into desktop/src-tauri/caelus.exe -> $INSTDIR\caelus.exe
    # (matches installerHooks.nsi PATH registration and taskkill hooks).
    $CliDist = Join-Path $RepoRoot "dist\caelus.exe"
    if (-not (Test-Path -LiteralPath $CliDist -PathType Leaf)) {
        throw "Expected PyInstaller CLI binary not found at '$CliDist'."
    }
    $CliStage = Join-Path $RepoRoot "desktop\src-tauri\caelus.exe"
    Copy-Item -Force -LiteralPath $CliDist -Destination $CliStage
}

Write-Host "[3/4] Verifying sidecars and building Tauri NSIS installer..." -ForegroundColor Cyan
$ExpectedArtifacts = Get-ExpectedBundleArtifacts -Root $RepoRoot
if ($DryRun) {
    Write-Host "  Planned bundle verification checks:" -ForegroundColor DarkGray
    $ExpectedArtifacts | ForEach-Object { Write-Host "    exists: $_" -ForegroundColor DarkGray }
}
if (-not $DryRun -and -not $SkipTauri) {
    Test-BundleArtifacts -Paths $ExpectedArtifacts
    # Inject bundle.resources map at release-build time so clean checkouts without
    # gitignored desktop/src-tauri/caelus-daemon or caelus.exe still pass `cargo test`
    # (tauri-build 2.7.4 / tauri-utils 2.10.2 error on missing paths and empty globs).
    # Maps caelus-daemon -> $INSTDIR\caelus-daemon\ (preserving _internal/) and caelus.exe -> $INSTDIR\caelus.exe.
    $TauriOverride = Join-Path $env:TEMP ("caelus-tauri-resources-{0}.json" -f [guid]::NewGuid().ToString("N"))
    [System.IO.File]::WriteAllText(
        $TauriOverride,
        '{"bundle":{"resources":{"caelus-daemon":"caelus-daemon","caelus.exe":"caelus.exe"}}}'
    )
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

Write-Host "CAELUS v1.1.0 release pipeline complete." -ForegroundColor Green
