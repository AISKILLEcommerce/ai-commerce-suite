param([ValidateSet('open','capture','tests','scan','index','worker','verify','build')][string]$Action='open')
$ErrorActionPreference='Stop'
$work=Join-Path (Split-Path (Split-Path $PSScriptRoot)) work
$home3=Join-Path $work alpha52
$env:A3_PY=if($env:ALPHA_PYTHON){$env:ALPHA_PYTHON}else{"$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"}
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH="$work\runtime;$work\deps"
$env:TMP=$env:TEMP=$env:APPDATA=$home3
New-Item -ItemType Directory -Force -Path $home3|Out-Null
Push-Location $PSScriptRoot
try {
    if($Action -in 'open','capture','build'){
        $exe=Join-Path $home3 'QualityCenter.exe'
        & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:winexe "/out:$exe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll QualityCenter.cs
        if($LASTEXITCODE){throw 'build'}
        if($Action -eq 'capture'){
            $p=Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot -ArgumentList 'results\a3' -PassThru -WindowStyle Hidden
            if(!$p.WaitForExit(60000) -or $p.ExitCode){throw 'capture'}
        }elseif($Action -eq 'open'){Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot}
    }else{
        $name=@{tests='tests';scan='scan';index='import';worker='work';verify='verify'}[$Action]
        & $env:A3_PY "a3_$name.py"
        if($LASTEXITCODE){throw $Action}
    }
}finally{Pop-Location}
