@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto :venv
where py >nul 2>nul
if not errorlevel 1 goto :py
where python >nul 2>nul
if not errorlevel 1 goto :python
echo [STOP] Python is required. Install Python, then run this file again.
echo You can also run unpack_source.py using your installed Python interpreter.
pause
exit /b 1

:venv
".venv\Scripts\python.exe" "%~dp0unpack_source.py"
goto :result

:py
py -3 "%~dp0unpack_source.py"
goto :result

:python
python "%~dp0unpack_source.py"
goto :result

:result
set "APEX_UNPACK_EXIT=%ERRORLEVEL%"
if not "%APEX_UNPACK_EXIT%"=="0" echo Read the error above before continuing.
pause
exit /b %APEX_UNPACK_EXIT%
