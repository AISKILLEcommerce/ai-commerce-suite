param(
  [ValidateSet("fast","wall24","shadow","check","regress","special","benchmark","migrate","restore","lineage","build","all")]
  [string]$Action="check",
  [string]$RunId=""
)
$ErrorActionPreference="Stop"
$project=$PSScriptRoot
$work=if($env:ALPHA_WORK){$env:ALPHA_WORK}else{Join-Path (Split-Path (Split-Path $project)) "work"}
$python=if($env:ALPHA_PYTHON){$env:ALPHA_PYTHON}else{Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"}
if(!(Test-Path $python)){throw "Set ALPHA_PYTHON to Python 3.12"}
$env:PYTHONUTF8="1"
$env:PYTHONDONTWRITEBYTECODE="1"
$env:ALPHA_WORK=$work
$env:PYTHONPATH="$work\runtime;$work\deps"
$env:PLAYWRIGHT_BROWSERS_PATH="$work\browsers"
$env:APPDATA=$env:TEMP=$env:TMP="$work\alpha52"
New-Item -ItemType Directory -Path $env:TEMP -Force|Out-Null
function Invoke-AlphaPython {
  & $python @args
  if($LASTEXITCODE -ne 0){throw "Alpha test/tool failed ($LASTEXITCODE)"}
}
Push-Location $project
try {
  $steps=if($Action -eq "all"){@("build","regress","special","migrate","shadow","lineage","fast","benchmark","check")}else{@($Action)}
  foreach($step in $steps){
    switch($step){
      "regress" {Invoke-AlphaPython alpha/regress.py}
      "special" {
        & $python alpha/special.py 2>results/special.log
        if($LASTEXITCODE -ne 0){throw "Check results/special.log"}
        & $python alpha/facts.py 2>results/facts.log
        if($LASTEXITCODE -ne 0){throw "Check results/facts.log"}
        & $python alpha/receipt_probe.py 2>results/receipt.log
        if($LASTEXITCODE -ne 0){throw "Check results/receipt.log"}
        & $python alpha/faults.py 2>results/faults.log
        if($LASTEXITCODE -ne 0){throw "Check results/faults.log"}
        Get-Content results/special.log -Tail 5
      }
      "benchmark" {Invoke-AlphaPython alpha/bench.py; Invoke-AlphaPython alpha/summary.py}
      "fast" {Invoke-AlphaPython alpha/soak.py fast}
      "wall24" {Invoke-AlphaPython alpha/soak.py wall24}
      "shadow" {Invoke-AlphaPython alpha/shadow.py}
      "lineage" {Invoke-AlphaPython alpha/lineage.py}
      "migrate" {Invoke-AlphaPython alpha/migrate.py}
      "restore" {Invoke-AlphaPython alpha/migrate.py restore $RunId}
      "check" {Invoke-AlphaPython alpha/check.py}
      "build" {
        $output=Join-Path $env:TEMP "Alpha-compile-only.dll"
        $sources=(Get-ChildItem -LiteralPath $project -Filter "*.cs").FullName
        & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:library "/out:$output" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll $sources
        if($LASTEXITCODE -ne 0){throw "Compile failed"}
        Get-FileHash $output
      }
    }
  }
} finally {Pop-Location}

