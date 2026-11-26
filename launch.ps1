[CmdletBinding()]
param([switch]$DryRun,[switch]$InstallShortcut,[switch]$SingleDisplay,[string]$MainDisplay,[string]$MarqueeDisplay,[switch]$AttendedPanel,[switch]$NoPanelLights)
$ErrorActionPreference='Stop'
if ($AttendedPanel -and $NoPanelLights) { throw 'AttendedPanel and NoPanelLights cannot be used together.' }
if ($InstallShortcut -and ($AttendedPanel -or $NoPanelLights)) { throw 'Only the normal launcher can be installed as a shortcut.' }
if ($InstallShortcut) {
    $desktop=[Environment]::GetFolderPath('DesktopDirectory')
    if (![IO.Directory]::Exists($desktop)) { throw 'Per-user desktop unavailable' }
    $path=Join-Path $desktop 'Character Arcade.lnk'
    if (Test-Path -LiteralPath $path) { throw "Already exists; not overwriting: $path" }
    if ($DryRun) { Write-Output "Would create: $path"; exit 0 }
    $temp=Join-Path ([IO.Path]::GetTempPath()) ("arcade-"+[guid]::NewGuid()+'.lnk')
    try {
        $shell=New-Object -ComObject WScript.Shell
        $s=$shell.CreateShortcut($temp)
        $s.TargetPath=Join-Path $PSScriptRoot 'Start Arcade.cmd'
        $s.WorkingDirectory=$PSScriptRoot
        $s.Description='Character Arcade - independent cabinet frontend'
        $s.WindowStyle=7
        $s.Save()
        [IO.File]::Copy($temp,$path,$false)
        $verify=$shell.CreateShortcut($path)
        if ($verify.TargetPath -ne $s.TargetPath) { throw 'Shortcut verification failed' }
        Write-Output "Installed: $path -> $($verify.TargetPath)"
    } finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
    exit 0
}
$launcher=Join-Path $PSScriptRoot 'arcade_launcher.py'
$opts=@($launcher)
if ($DryRun) { $opts+='--dry-run' }
if ($AttendedPanel) { $opts+='--attended-panel' }
if ($NoPanelLights) { $opts+='--no-panel-lights' }
if ($SingleDisplay) { $opts+='--single-display' }
if ($MainDisplay) { $opts+=@('--main-display',$MainDisplay) }
if ($MarqueeDisplay) { $opts+=@('--marquee-display',$MarqueeDisplay) }
if (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3 @opts } else { & python.exe @opts }
exit $LASTEXITCODE
