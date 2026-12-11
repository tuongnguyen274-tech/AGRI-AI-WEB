# Starts the AGRI-AI real hardware demo from a fully stopped Windows laptop.
# Does not edit .env, passwords, firmware, or database volumes.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

Write-Host 'AGRI-AI: checking Docker Desktop...' -ForegroundColor Cyan
& docker info --format '{{.ServerVersion}}' 1>$null
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is not running. Open Docker Desktop and retry.' }

foreach ($required in @('.env','mqtt/config/passwords','mqtt/private/adapter_password','mqtt/private/device_keys.json')) {
  if (-not (Test-Path $required)) { throw "Missing $required. Recover the EXISTING private file; do not replace it with a placeholder." }
}

$cfg = @(Get-NetIPConfiguration | Where-Object {
    $_.IPv4Address -and $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up'
})
$ips = @()
foreach ($c in $cfg) {
  foreach ($addr in @($c.IPv4Address)) {
    if ($addr.IPAddress -and $addr.IPAddress -notlike '169.254.*' -and
        $addr.IPAddress -notlike '172.25.*' -and
        $addr.IPAddress -notlike '127.*') {
      $ips += [pscustomobject]@{ Interface = $c.InterfaceAlias; IP = $addr.IPAddress }
    }
  }
}
if ($ips.Count -eq 0) { throw 'No active LAN interface with a default gateway. Connect Wi-Fi/router first, then retry.' }
Write-Host 'Active local interfaces:' -ForegroundColor Cyan
for ($i=0; $i -lt $ips.Count; $i++) { Write-Host ("  [{0}] {1}: {2}" -f ($i+1),$ips[$i].Interface,$ips[$i].IP) }
if ($ips.Count -eq 1) { $choice = 1 }
else {
  $answer = Read-Host 'Choose the interface reachable by your ESP32 (number)'
  $choice = 0
  if (-not [int]::TryParse($answer,[ref]$choice)) { throw 'Invalid interface selection.' }
}
if ($choice -lt 1 -or $choice -gt $ips.Count) { throw 'Invalid interface selection.' }
$env:AGRI_MQTT_BIND_IP = $ips[$choice-1].IP
Write-Host "Selected broker LAN host: $env:AGRI_MQTT_BIND_IP :1883" -ForegroundColor Yellow
Write-Host 'IMPORTANT: ESP32 firmware Wi-Fi and MQTT_HOST must also match this network.' -ForegroundColor Yellow
$answer = Read-Host 'Start web, db, mqtt, adapter, gateway, control using this IP? (Y/N)'
if ($answer -notin @('Y','y','YES','yes')) { throw 'Start canceled; no services changed.' }

$files = @('-f','docker-compose.yml','-f','compose.mqtt.yml','-f','compose.adapter.yml','-f','compose.gateway.yml','-f','compose.control.yml')
& docker compose @files config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose validation failed. Check config files and .env.' }
# Recreate MQTT explicitly so a changed IP actually takes effect.
& docker compose @files up -d --build --force-recreate mqtt
if ($LASTEXITCODE -ne 0) { throw 'MQTT broker startup failed. Check port/bind and firewall.' }
& docker compose @files up -d --build
if ($LASTEXITCODE -ne 0) { throw 'Full stack start failed. Check docker compose ps/logs.' }
& docker compose @files ps
if ($LASTEXITCODE -ne 0) { throw 'Container status check failed.' }
Write-Host 'Published MQTT binding:' -ForegroundColor Green
& docker port agri-ai-web-mqtt-1 1883
Write-Host 'Open http://localhost:8000 and verify fresh ESP32 readings. See README.md sections C-F.' -ForegroundColor Green
