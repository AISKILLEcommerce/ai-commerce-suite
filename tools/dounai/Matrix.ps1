param([ValidateSet('open','test','build','verify','bench','media','checks','dual')][string]$Action='open')
$ErrorActionPreference='Stop'
$work=Join-Path (Split-Path (Split-Path $PSScriptRoot)) work
$lab=Join-Path $work alpha52
$env:A3_PY=if($env:ALPHA_PYTHON){$env:ALPHA_PYTHON}else{"$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"}
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH="$work\runtime;$work\deps"
$env:TMP=$env:TEMP=$env:APPDATA=$lab
Push-Location $PSScriptRoot
try{
    if($Action -in 'open','test','build'){
        $exe=Join-Path $lab ('Matrix-'+$Action+'.exe')
        & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:winexe /main:MatrixWindow "/out:$exe" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll QualityCenter.cs MatrixWindow.cs
        if($LASTEXITCODE){throw 'build'}
        if($Action -eq 'test'){
            $p=Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot -ArgumentList test -PassThru -WindowStyle Hidden
            if(!$p.WaitForExit(180000) -or $p.ExitCode){throw 'see results/dual/ui.log'}
        }elseif($Action -eq 'open'){Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot}
    }elseif($Action -eq 'dual'){
        foreach($file in 'studio_reference.py','studio_tests.py','studio_browser.py'){
            & $env:A3_PY $file
            if($LASTEXITCODE){throw $file}
        }
    }elseif($Action -eq 'bench'){
        foreach($a in '50 1','50 7','500 1'){
            $params=$a.Split(' ')
            & $env:A3_PY matrix_test.py @params
            if($LASTEXITCODE){throw $Action}
        }
    }else{
        $name=@{checks='test';media='media';verify='verify'}[$Action]
        & $env:A3_PY "matrix_$name.py"
        if($LASTEXITCODE){throw $Action}
    }
}finally{Pop-Location}
