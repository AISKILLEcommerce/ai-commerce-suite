$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            & py -3.12 -m venv .venv
        } else {
            & python -m venv .venv
        }
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 with PATH enabled, then retry.' }
    }
    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath '.venv\deps-ready')) {
        & $venvPython -m pip install -r requirements-lock.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check network and retry.' }
        New-Item -ItemType File -Path '.venv\deps-ready' -Force | Out-Null
    }
    if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
    & $venvPython launch.py
    if ($LASTEXITCODE -ne 0) { throw 'Startup failed. Check Python, FFmpeg and data/logs.' }
} catch {
    Write-Host $_ -ForegroundColor Red
    exit 1
}
