@echo off
setlocal DisableDelayedExpansion
call "%~dp0dispatch.cmd" maintain
set "code=%errorlevel%"
pause
exit /b %code%
