@echo off
setlocal DisableDelayedExpansion
call "%~dp0dispatch.cmd" open --offline
set "code=%errorlevel%"
if not "%code%"=="0" pause
exit /b %code%
