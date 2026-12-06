param(
    [switch]$WithMqttSimulator,
    [switch]$NoLogWindows
)

$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
Set-Location $project

$compose = @(
    '-f', 'docker-compose.yml',
    '-f', 'compose.mqtt.yml',
    '-f', 'compose.adapter.yml',
    '-f', 'compose.gateway.yml',
    '-f', 'compose.control.yml'
)

if ($WithMqttSimulator) {
    $compose += @('-f', 'compose.mqtt-simulator.yml')
}

Write-Host 'Starting AGRI-AI services...' -ForegroundColor Green
& docker compose @compose up -d --build
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed to start.' }
& docker compose @compose ps
if ($LASTEXITCODE -ne 0) { throw 'Unable to check Docker services.' }

Write-Host 'Open AGRI-AI at http://localhost:8000' -ForegroundColor Green

if (-not $NoLogWindows) {
    $services = @('web', 'gateway', 'adapter', 'control')
    if ($WithMqttSimulator) { $services += 'mqtt_simulator' }

    foreach ($service in $services) {
        $composeArguments = ($compose | ForEach-Object { '"' + $_ + '"' }) -join ' '
        $command = "Set-Location '$project'; Write-Host '$service logs'; docker compose $composeArguments logs -f --tail=25 $service"
        Start-Process powershell.exe -WorkingDirectory $project -ArgumentList @(
            '-NoExit', '-Command', $command
        )
    }
}
