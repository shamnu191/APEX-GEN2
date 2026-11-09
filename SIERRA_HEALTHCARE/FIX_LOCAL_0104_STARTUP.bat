@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title APEX Gen2 - Local Migration and Startup Check
if not exist ".venv\Scripts\python.exe" (
    echo [SETUP] Run RUN_ERP.bat first to create the local Python environment.
    pause
    exit /b 2
)
if not exist ".env" (
    echo [SETUP] Copy your existing .env here before running the local updater.
    echo Do not post your database password in chat.
    pause
    exit /b 2
)
echo Close APEX on all computers using this database, and close database query tabs.
echo This local-only tool will keep a full backup and a separate rehearsal database.
echo Your working database is changed only after you type the confirmation.
echo.
".venv\Scripts\python.exe" tools\fix_local_0104_startup.py
if errorlevel 1 goto :stopped
echo.
echo [SUCCESS] Migration check passed. Starting APEX...
call RUN_ERP.bat
exit /b %ERRORLEVEL%
:stopped
echo.
echo [STOP] Read the specific message above. Do not stamp or reset the database.
pause
exit /b 2
