@echo off
rem Doble clic: instala DXVK, Option.ini y dxvk.conf y crea el acceso directo. Opciones: setup_windows.ps1 -?
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_windows.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
