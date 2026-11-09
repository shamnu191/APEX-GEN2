@echo off
setlocal EnableExtensions
cd /d "%~dp0"
REM Local database catch-up only. Does not pull, push, deploy, or copy records.
call FIX_LOCAL_0104_STARTUP.bat
exit /b %ERRORLEVEL%
