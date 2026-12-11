param([switch]$StopWeb)
Set-Location (Split-Path $PSScriptRoot -Parent)
$compose = @('-f','docker-compose.yml','-f','compose.mqtt.yml','-f','compose.adapter.yml','-f','compose.gateway.yml','-f','compose.control.yml','-f','compose.mqtt-simulator.yml')
Write-Host 'Stopping only optional simulator and publisher; PostgreSQL is preserved.'
& docker compose @compose stop mqtt_simulator control
if ($StopWeb) { & docker compose @compose stop web }
Write-Host 'No database volumes were removed. Never use docker compose down -v.'
