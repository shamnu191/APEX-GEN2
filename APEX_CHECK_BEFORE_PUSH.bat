@echo off
setlocal
cd /d "%~dp0"
echo.
echo APEX GEN2 0131 - MIGRATION SOURCE CHECK (NO DATABASE CHANGES)
echo.
where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Activate Python or install it first.
    pause
    exit /b 1
)
python -m deploy.source_check --clean-known-extras
set "CODE=%ERRORLEVEL%"
echo.
if not "%CODE%"=="0" echo STOP: Fix migration files before GitHub push.
if "%CODE%"=="0" echo Source check PASSED. This is not a database restore test.
pause
exit /b %CODE%
