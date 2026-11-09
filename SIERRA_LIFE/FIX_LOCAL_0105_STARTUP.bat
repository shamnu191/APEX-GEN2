@echo off
cd /d "%~dp0"
call FIX_LOCAL_0104_STARTUP.bat
exit /b %ERRORLEVEL%
