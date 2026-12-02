@echo off
setlocal
chcp 65001 >nul
title Whimbox Updater

if exist "%~dp0whimbox-updater.exe" (
  "%~dp0whimbox-updater.exe" --cli %* --pause
  exit /b
)

set "DIR=%~dp0"
set "PY="
for /l %%I in (1,1,12) do call :find_python
if not defined PY if exist "C:\Program Files\whimbox_app\python-embedded\python.exe" (
  set "PY=C:\Program Files\whimbox_app\python-embedded\python.exe"
)
if defined PY (
  "%PY%" "%~dp0whimbox_updater.py" --cli %* --pause
  exit /b %errorlevel%
)
where python >nul 2>nul
if not errorlevel 1 (
  python "%~dp0whimbox_updater.py" --cli %* --pause
  exit /b %errorlevel%
)
echo [ERROR] Python runtime was not found. Download whimbox-updater.exe from Releases.
pause
exit /b 2

:find_python
if defined PY exit /b
if exist "%DIR%python-embedded\python.exe" (
  set "PY=%DIR%python-embedded\python.exe"
  exit /b
)
for %%P in ("%DIR%..") do set "DIR=%%~fP\"
exit /b
