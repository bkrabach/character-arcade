# One-time optional setup. This is a separate cabinet credential; no global environment change.
$ErrorActionPreference='Stop'
$folder=Join-Path $env:LOCALAPPDATA 'AfterHoursArcade'
$key=Read-Host 'Enter the OpenAI project key for Character Arcade (hidden)' -AsSecureString
try {
    if ($key.Length -lt 12) {throw 'No valid key supplied; nothing saved.'}
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    $cipher=ConvertFrom-SecureString $key
    [IO.File]::WriteAllText((Join-Path $folder 'openai.user.dpapi'),$cipher,[Text.Encoding]::ASCII)
    Write-Output 'Saved for this Windows user only. Restart Character Arcade.'
} finally {$key.Dispose()}
