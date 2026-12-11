param([switch]$WithMqttSimulator, [switch]$OpenTerminals)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$compose = @('-f','docker-compose.yml','-f','compose.mqtt.yml','-f','compose.adapter.yml','-f','compose.gateway.yml','-f','compose.control.yml')
if ($WithMqttSimulator) { $compose += @('-f','compose.mqtt-simulator.yml') }
Write-Host 'Starting AGRI-AI v0.11.0 using existing database and MQTT settings...'
& docker compose @compose up -d --build
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose startup failed. Check logs before continuing.' }
& docker compose @compose ps
Write-Host 'Website: http://localhost:8000'
Write-Host 'MQTT: 127.0.0.1:1883 (not public)'
if ($OpenTerminals) {
  $project = (Get-Location).Path
  foreach ($service in @('web','adapter','control','gateway','mqtt')) {
    $cmd = "Set-Location '$project'; docker compose $($compose -join ' ') logs -f --tail=30 $service"
    Start-Process powershell.exe -WorkingDirectory $project -ArgumentList '-NoExit','-Command',$cmd
  }
  if ($WithMqttSimulator) {
    Start-Process powershell.exe -WorkingDirectory $project -ArgumentList '-NoExit','-Command',
      "Set-Location '$project'; docker compose $($compose -join ' ') logs -f --tail=30 mqtt_simulator"
  }
}
