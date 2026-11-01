@echo off
setlocal
cd /d "%~dp0"
echo APEX 0118 - LOCAL MIGRATION FILE CHECK. No database access. No automatic push.
where python >nul 2>nul
if errorlevel 1 (
    echo Python is required. Install Python or add it to PATH, then run this again.
    pause
    exit /b 1
)
python -m deploy.source_check --clean-known-extras
set "CODE=%ERRORLEVEL%"
echo.
if not "%CODE%"=="0" echo STOP: Do not push until the source check passes.
if "%CODE%"=="0" echo Source is consistent. This is not a live-database or restore test.
pause
exit /b %CODE%
