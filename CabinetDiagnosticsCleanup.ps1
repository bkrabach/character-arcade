# Install once with -Mode Install -Python <absolute private python.exe>.
[CmdletBinding()]
param([Parameter(Mandatory)][ValidateSet('Install','Run','Disable','Preview')][string]$Mode,
      [string]$Python)
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$name = 'Character Arcade Diagnostics Cleanup - ' + $user.User.Value
$description = "Character Arcade diagnostics maintenance: $PSCommandPath"
if ($Mode -in @('Install','Disable')) {
    $existing = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $name
    if ($existing -and $existing.Description -ne $description) { throw 'Refusing to change an unrelated task.' }
    if ($Mode -eq 'Disable') {
        if ($existing) { Disable-ScheduledTask -InputObject $existing | Out-Null }
        return
    }
}
if (![IO.Path]::IsPathRooted($Python) -or !(Test-Path -LiteralPath $Python -PathType Leaf) -or [IO.Path]::GetFileName($Python) -ne 'python.exe') { throw 'Supply an absolute path to a private python.exe.' }
$journal = Join-Path $PSScriptRoot 'diagnostics.py'
if (!(Test-Path -LiteralPath $journal -PathType Leaf)) { throw 'Missing cabinet diagnostics.py' }
if ($Mode -eq 'Install') {
    $actual = & $Python -I -c 'import sys;print(sys.executable)'
    if ($LASTEXITCODE -ne 0 -or $actual -ne $Python) { throw 'Private interpreter verification failed.' }
    $action = New-ScheduledTaskAction -Execute (Join-Path $PSHOME 'powershell.exe') -WorkingDirectory $PSScriptRoot -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Mode Run -Python "{1}"' -f $PSCommandPath,$Python)
    $trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddHours(1)) -RepetitionInterval (New-TimeSpan -Hours 1)
    # Do not wake the cabinet. Catch up when Windows makes the missed run
    # available; the diagnostics CLI also guards against overlap with manual runs.
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    $principal = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description $description -Force | Out-Null
    return
}
$root = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'AfterHoursArcade'
$flag = if ($Mode -eq 'Preview') { '--cleanup-preview' } else { '--cleanup-only' }
& $Python -I -B $journal --data-dir $root $flag
exit $LASTEXITCODE
