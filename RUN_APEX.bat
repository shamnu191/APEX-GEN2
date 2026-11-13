@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" launch_apex.py %*
  goto :finished
)
where py >nul 2>nul
if not errorlevel 1 (
  py -3 launch_apex.py %*
  goto :finished
)
python launch_apex.py %*
:finished
set "APEX_EXIT=%ERRORLEVEL%"
if not "%APEX_EXIT%"=="0" (
  echo Read the message above. For a local schema update, run APEX_UPDATE.bat. See START_HERE_0162.md.
  pause
)
exit /b %APEX_EXIT%
