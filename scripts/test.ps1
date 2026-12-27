$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

Write-Host "Ejecutando pruebas de MemoryVault..." -ForegroundColor Yellow
python -m unittest discover -s tests -v
exit $LASTEXITCODE
