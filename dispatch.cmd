@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "dispatch_python=python"
if exist "runtime\python-x64\python.exe" set "dispatch_python=runtime\python-x64\python.exe"
"%dispatch_python%" -I -B -S -X utf8 dispatch.py %*
exit /b %errorlevel%
