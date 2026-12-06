@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0DEMO_REAL_START.ps1"
if errorlevel 1 (echo DEMO START FAILED - see message above. & pause & exit /b 1)
pause
