@echo off
cd /d "%~dp0"
docker compose -f docker-compose.yml -f compose.mqtt.yml -f compose.adapter.yml -f compose.gateway.yml -f compose.control.yml stop
if errorlevel 1 (echo DEMO STOP FAILED - see message above. & pause & exit /b 1)
echo Services stopped. Data volumes preserved.
pause
