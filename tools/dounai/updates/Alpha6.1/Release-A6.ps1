param(
    [Parameter(Mandatory=$true)][string]$Registry,
    [ValidateSet('Start','Stop','Status','InstallTask','RemoveTask','Run')][string]$Action='Status',
    [string]$Python=$env:ALPHA_PYTHON
)
$ErrorActionPreference='Stop'
$Registry=[IO.Path]::GetFullPath($Registry)
$scriptFile=Join-Path $PSScriptRoot 'release_a6.py'
if(!$Python){
    $localPython=Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    $Python=if(Test-Path -LiteralPath $localPython){$localPython}else{'python.exe'}
}
$pythonExe=(Get-Command $Python -ErrorAction Stop).Source
& $pythonExe -c "import sys; sys.exit(sys.version_info < (3,12))"
if($LASTEXITCODE){throw '需要独立安装 Python 3.12+ 或设置 ALPHA_PYTHON'}
$env:PYTHONUTF8='1'
$hash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($Registry.ToUpperInvariant()))).Substring(0,12)
$taskName="Dounai Release Alpha 6 $hash"
switch($Action) {
    Start {
        & $pythonExe $scriptFile --db $Registry enable
        if($LASTEXITCODE){throw "发布启动失败 $LASTEXITCODE"}
        Start-Process -WindowStyle Hidden -FilePath $pythonExe -ArgumentList ('"{0}" --db "{1}" serve' -f $scriptFile,$Registry) -RedirectStandardError "$Registry.worker-error.log" -RedirectStandardOutput "$Registry.worker-output.log"
    }
    Stop { & $pythonExe $scriptFile --db $Registry stop }
    Status { & $pythonExe $scriptFile --db $Registry status }
    Run { & $pythonExe $scriptFile --db $Registry serve }
    InstallTask {
        $user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
        $scheduledAction=New-ScheduledTaskAction -Execute (Get-Command pwsh).Source -Argument ('-NoProfile -WindowStyle Hidden -File "{0}" -Registry "{1}" -Python "{2}" -Action Run' -f $PSCommandPath,$Registry,$pythonExe)
        $settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
        Register-ScheduledTask -TaskName $taskName -Action $scheduledAction -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) -Settings $settings -User $user -Force
    }
    RemoveTask { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }
}
