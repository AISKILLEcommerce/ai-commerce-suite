param([int]$Port = 8765, [string]$IndexUrl = 'https://pypi.org/simple')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $bundledPython = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    if (Test-Path -LiteralPath $bundledPython) { & $bundledPython -m venv .venv }
    else { & python -m venv .venv }
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
}
$lockHash = (Get-FileHash -LiteralPath 'requirements.lock.txt' -Algorithm SHA256).Hash
$markerPath = Join-Path $PSScriptRoot '.venv\lab-dependencies.sha256'
$installedHash = if (Test-Path -LiteralPath $markerPath) { (Get-Content -LiteralPath $markerPath -Raw).Trim() } else { '' }
if ($installedHash -ne $lockHash) {
    & $pythonPath -m pip install -r requirements.lock.txt --index-url $IndexUrl
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed; rerun to retry.' }
    Set-Content -LiteralPath $markerPath -Value $lockHash
}
& $pythonPath -m uvicorn lab.app:app --host 127.0.0.1 --port $Port --workers 1
