$VenvExe = Join-Path $PSScriptRoot ".venv\Scripts\caelus.exe"
$VenvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

if (Test-Path $VenvExe) {
    & $VenvExe @args
    exit $LASTEXITCODE
} elseif (Test-Path $VenvPy) {
    & $VenvPy -m caelus @args
    exit $LASTEXITCODE
} else {
    Write-Error "CAELUS virtual environment not found at '$PSScriptRoot\.venv'. Create it and install with: python -m venv .venv; .\.venv\Scripts\pip install -e ."
    exit 1
}
