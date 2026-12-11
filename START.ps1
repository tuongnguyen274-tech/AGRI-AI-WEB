# Start AGRI-AI after opening Docker Desktop.
# Run from the project folder: .\START.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Test-Path '.\scripts\START_V11.ps1')) {
    throw 'Missing v0.11 startup script. Check the installed project files.'
}

& '.\scripts\START_V11.ps1'

if ($LASTEXITCODE -ne 0) {
    throw 'Docker could not start. Read the error above.'
}

Write-Host ''
Write-Host 'Open http://localhost:8000 in your browser.' -ForegroundColor Green
