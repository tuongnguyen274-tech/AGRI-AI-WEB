param(
    [string]$ServerIp = "",
    [int]$GreenhouseId = 1,
    [int]$CameraIndex = 0,
    [double]$Fps = 10.0,
    [string]$Token = "agri-edge-dev-token",
    [switch]$Preview
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not $ServerIp) {
    $ServerIp = Read-Host "Nhap IP cua Laptop 2 (Web Server), vi du 192.168.1.25 (hoac 127.0.0.1 neu test cung 1 may)"
}

$wsUrl = "ws://${ServerIp}:8000/api/edge-vision/ws"
$argsList = @(
    "edge_cam_worker.py",
    "--server", $wsUrl,
    "--greenhouse-id", "$GreenhouseId",
    "--camera", "$CameraIndex",
    "--fps", "$Fps",
    "--token", $Token
)
if ($Preview) {
    $argsList += "--preview"
}

Write-Host "Starting AGRI-AI Edge Node -> $wsUrl (Greenhouse ID=$GreenhouseId)..." -ForegroundColor Green
python @argsList
