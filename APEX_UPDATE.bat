@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run SETUP_APEX.bat first. Keep your existing root .env.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" tools\update_apex.py %*
set "APEX_EXIT=%ERRORLEVEL%"
if not "%APEX_EXIT%"=="0" pause
exit /b %APEX_EXIT%
