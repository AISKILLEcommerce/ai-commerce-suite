param(
    [string]$Config="",
    [switch]$Once
)
$ErrorActionPreference='Stop'
$work=Join-Path (Split-Path (Split-Path $PSScriptRoot)) work
$python=if($env:ALPHA_PYTHON){$env:ALPHA_PYTHON}else{Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'}
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH="$work\runtime;$work\deps"
if(!$Config){$Config=Join-Path $work 'alpha52\rollover.json'}
Set-Location $PSScriptRoot
if($Once){& $python rollover_worker.py $Config --once}else{& $python rollover_worker.py $Config}
exit $LASTEXITCODE
