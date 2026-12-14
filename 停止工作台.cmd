@echo off
setlocal DisableDelayedExpansion
call "%~dp0dispatch.cmd" stop
set "code=%errorlevel%"
if not "%code%"=="0" pause
exit /b %code%
