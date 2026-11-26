@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0launch.ps1" %*
if errorlevel 1 (
  echo Arcade launcher stopped with an error. See the diagnostic above.
  pause
  exit /b 1
)
