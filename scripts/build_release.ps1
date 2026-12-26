<#
.SYNOPSIS
    Builds the self-contained CAELUS v1.0.0 Windows 11 Desktop & CLI Release.

.DESCRIPTION
    1. Builds the Vite + React desktop frontend (`npm run build`)
    2. Builds `caelus-daemon` (--onedir) and `caelus.exe` CLI via PyInstaller (`caelus.spec`)
    3. Stages `dist/caelus-daemon` into `desktop/src-tauri/caelus-daemon`
    4. Verifies required sidecars (`bundle.externalBin` + staged daemon) are present
       and builds the Tauri v2 NSIS installer (`cargo tauri build`)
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

# Returns the sidecar paths the NSIS bundle expects: every `bundle.externalBin`
# entry (suffixed with the target triple, as Tauri requires) plus the staged daemon.
function Get-ExpectedBundleArtifacts {
    param(
        [string]$Root,
        [string]$TargetTriple = "x86_64-pc-windows-msvc"
    )
    $TauriDir = Join-Path $Root "desktop\src-tauri"
    $Conf = Get-Content -Raw (Join-Path $TauriDir "tauri.conf.json") | ConvertFrom-Json
    $Paths = @()
    foreach ($Bin in @($Conf.bundle.externalBin)) {
        $Paths += Join-Path $TauriDir ("{0}-{1}.exe" -f ($Bin -replace "/", "\"), $TargetTriple)
    }
    $Paths += Join-Path $TauriDir "caelus-daemon\caelus-daemon.exe"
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
    $DaemonDist = Join-Path $RepoRoot "dist\caelus-daemon"
    if (-not (Test-Path $DaemonDist)) {
        throw "Expected PyInstaller output not found at '$DaemonDist'."
    }
    $DaemonStage = Join-Path $RepoRoot "desktop\src-tauri\caelus-daemon"
    if (Test-Path $DaemonStage) { Remove-Item -Recurse -Force $DaemonStage }
    Copy-Item -Recurse -Force $DaemonDist $DaemonStage
}

Write-Host "[3/4] Verifying sidecars and building Tauri NSIS installer..." -ForegroundColor Cyan
$ExpectedArtifacts = Get-ExpectedBundleArtifacts -Root $RepoRoot
if ($DryRun) {
    Write-Host "  Planned bundle verification checks:" -ForegroundColor DarkGray
    $ExpectedArtifacts | ForEach-Object { Write-Host "    exists: $_" -ForegroundColor DarkGray }
}
if (-not $DryRun -and -not $SkipTauri) {
    Test-BundleArtifacts -Paths $ExpectedArtifacts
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
