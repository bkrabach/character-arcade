@echo off
setlocal
if /I "%~1"=="--check" goto check
if not "%~1"=="" (
  echo Usage: %~nx0 [--check]
  exit /b 2
)
echo Physical control-panel test. Close Big Box, LaunchBox, MAME and LEDBlinky first.
echo This can light controls and engage the configured restrictor.
echo Expected Talk control: top-center button sends F3. Check this separately from the LEDs.
choice /C YN /N /M "Are you at the cabinet and ready to enable physical outputs [Y/N]? "
if not "%errorlevel%"=="1" exit /b 0
call "%~dp0Start Arcade.cmd" -AttendedPanel
exit /b %errorlevel%

:check
where py.exe >nul 2>&1
if errorlevel 1 goto check_python
py.exe -3 "%~dp0panel_bridge.py" --check
exit /b %errorlevel%

:check_python
python.exe "%~dp0panel_bridge.py" --check
exit /b %errorlevel%
