@echo off
setlocal
cd /d "%~dp0"
call RUN_APEX.bat --setup
set "APEX_EXIT=%ERRORLEVEL%"
if "%APEX_EXIT%"=="0" pause
exit /b %APEX_EXIT%
