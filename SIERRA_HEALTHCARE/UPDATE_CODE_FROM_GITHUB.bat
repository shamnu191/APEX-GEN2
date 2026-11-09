@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
title APEX Gen2 - Optional Local Code Update

set "APEX_CODE_SYNC_PYTHON=python"
if exist ".venv\Scripts\python.exe" set "APEX_CODE_SYNC_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist ".venv\Scripts\python.exe" (
    where python >nul 2>&1
    if errorlevel 1 (
        echo [STOP] Python was not found. Install Python or use GitHub Desktop to pull the correct development checkout.
        pause
        exit /b 2
    )
)

set "APEX_CODE_SYNC_FOLDER="
set "APEX_CODE_SYNC_CHECK="
if /I "%~1"=="--check" (
    set "APEX_CODE_SYNC_CHECK=--check"
) else (
    if not "%~1"=="" set "APEX_CODE_SYNC_FOLDER=%~1"
)
if not "%~2"=="" (
    if /I not "%~2"=="--check" goto :usage
    set "APEX_CODE_SYNC_CHECK=--check"
)
if not "%~3"=="" goto :usage

echo This optional helper updates local source code only.
echo It never pushes, deploys, starts APEX, or updates database records.
echo Stop the APEX window and finish other Git operations before pulling.
echo.
if defined APEX_CODE_SYNC_FOLDER (
    "%APEX_CODE_SYNC_PYTHON%" "%~dp0tools\update_code_from_github.py" --repo "%APEX_CODE_SYNC_FOLDER%" %APEX_CODE_SYNC_CHECK%
) else (
    "%APEX_CODE_SYNC_PYTHON%" "%~dp0tools\update_code_from_github.py" %APEX_CODE_SYNC_CHECK%
)
set "APEX_CODE_SYNC_RESULT=%ERRORLEVEL%"
echo.
pause
exit /b %APEX_CODE_SYNC_RESULT%

:usage
echo Usage: UPDATE_CODE_FROM_GITHUB.bat ["C:\path\to\existing-checkout"] [--check]
echo With no folder, the helper checks this application folder.
pause
exit /b 2
