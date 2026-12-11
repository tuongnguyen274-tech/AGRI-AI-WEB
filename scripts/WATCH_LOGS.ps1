param([ValidateSet('web','adapter','mqtt','control','gateway','mqtt_simulator')] [string]$Service = 'adapter')
Set-Location (Split-Path $PSScriptRoot -Parent)
$compose = @('-f','docker-compose.yml','-f','compose.mqtt.yml','-f','compose.adapter.yml','-f','compose.gateway.yml','-f','compose.control.yml','-f','compose.mqtt-simulator.yml')
& docker compose @compose logs --tail=100 -f $Service
