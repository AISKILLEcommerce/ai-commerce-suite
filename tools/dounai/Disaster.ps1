# Explicit local removable media only. NAS requires a separate reviewed destination.
param([Parameter(Mandatory)][ValidateSet("plan","backup","restore")]$Action,
      [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$Drive,
      [string]$SetId,[string]$NewFolder)
$ErrorActionPreference="Stop"
$work=Join-Path (Split-Path (Split-Path $PSScriptRoot)) work
$disk=(Get-Partition -DriveLetter $Drive).DiskNumber
if($null -eq $disk -or $disk -in (Get-Partition -DriveLetter C,D).DiskNumber){throw '必须使用不同物理磁盘'}
if((Get-Disk -Number $disk).BusType -ne 'USB'){throw '此工具仅用于直连独立 USB 磁盘'}
$dest=Join-Path ($Drive+':\') 'DounaiRecovery'
if(Test-Path $dest){if((Get-Item $dest).Attributes -band [IO.FileAttributes]::ReparsePoint){throw '不可使用链接'}}
if($Action -eq 'plan'){Get-Volume -DriveLetter $Drive;return}
function Copy-CheckedTree([string]$Source,[string]$Target){
    if(Test-Path $Target){throw "必须使用新目录 $Target"}
    $null=New-Item -ItemType Directory -Path $Target
    foreach($file in Get-ChildItem -LiteralPath $Source -Force){
        if($file.Attributes -band [IO.FileAttributes]::ReparsePoint){throw "不允许重定向 $file"}
        $next=Join-Path $Target $file.Name
        if($file.PSIsContainer){Copy-CheckedTree $file.FullName $next}
        else{
            [IO.File]::Copy($file.FullName,$next,$false)
            if((Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $next).Hash){throw "哈希错误 $file"}
        }
    }
}
if($Action -eq 'backup'){
    $target=Join-Path $dest ([guid]::NewGuid().ToString('N'))
    $null=New-Item -ItemType Directory -Path $target
    foreach($name in 'baseline','assets','alpha-vault','a3\objects','a3\frames','a3\verified'){
        Copy-CheckedTree (Join-Path $work $name) (Join-Path $target $name)
    }
    Copy-CheckedTree $PSScriptRoot (Join-Path $target 'source')
    $records=Get-ChildItem $target -Force -Recurse -File|ForEach-Object {
        [pscustomobject]@{rel=$_.FullName.Substring($target.Length+1);sha=(Get-FileHash -LiteralPath $_.FullName).Hash}
    }
    $manifest=Join-Path $target 'verified.csv'
    $records|Export-Csv $manifest -NoTypeInformation -Encoding UTF8
    Get-FileHash $manifest
    Write-Output $target
}else{
    if($SetId -notmatch '^[a-f0-9]{32}$' -or !$NewFolder -or (Test-Path $NewFolder)){throw '需备份编号及空的新目录'}
    $source=Join-Path $dest $SetId
    if((Get-Item $source).Attributes -band [IO.FileAttributes]::ReparsePoint){throw '拒绝重定向'}
    if(!(Test-Path "$source\verified.csv")){throw '未完成备份'}
    Copy-CheckedTree $source $NewFolder
    $root=(Resolve-Path $NewFolder).Path+'\'
    foreach($row in Import-Csv "$NewFolder\verified.csv"){
        $path=[IO.Path]::GetFullPath((Join-Path $root $row.rel))
        if(!$path.StartsWith($root) -or (Get-FileHash -LiteralPath $path).Hash -ne $row.sha){throw $row.rel}
    }
    Write-Output '已还原至新目录，尚未切换应用'
}
