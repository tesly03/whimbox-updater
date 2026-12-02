@echo off
call "%~dp0run_updater.bat" --no-frontend %*
exit /b %errorlevel%
