@echo off
setlocal DisableDelayedExpansion
set "runtime=%~dp0Client Files"
if /I "%~1"=="--classic" set "PHOENIX_STARTER_CLASSIC=1"
if not exist "%runtime%\python\pythonw.exe" goto :missing
if not exist "%runtime%\clan_wars_windows.pyw" goto :missing
start "" /d "%runtime%" "%runtime%\python\pythonw.exe" -B "%runtime%\clan_wars_windows.pyw" %*
exit /b %errorlevel%

:missing
echo Extract the entire Phoenix Rising ZIP before launching.
pause
exit /b 1
