$ErrorActionPreference = 'Stop'

Set-Location -LiteralPath $PSScriptRoot

uv sync --locked --group dev
if ($LASTEXITCODE -ne 0) {
    throw 'uv sync failed.'
}

uv run pyinstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name DockerManager `
    --icon (Join-Path $PSScriptRoot 'assets\docker-manager.ico') `
    --paths (Join-Path $PSScriptRoot 'src') `
    --add-data "$PSScriptRoot\docker-manager.ps1;." `
    --add-data "$PSScriptRoot\assets\docker-manager.ico;assets" `
    --add-data "$PSScriptRoot\assets\docker-manager.svg;assets" `
    --distpath (Join-Path $PSScriptRoot 'dist') `
    --workpath (Join-Path $PSScriptRoot 'build') `
    (Join-Path $PSScriptRoot 'src\docker_manager\main.py')
if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller build failed.'
}

Copy-Item `
    -LiteralPath (Join-Path $PSScriptRoot 'docker-manager.ps1') `
    -Destination (Join-Path $PSScriptRoot 'dist\docker-manager.ps1') `
    -Force

Write-Host "Release created: $(Join-Path $PSScriptRoot 'dist\DockerManager.exe')"
Write-Host "PowerShell console script copied: $(Join-Path $PSScriptRoot 'dist\docker-manager.ps1')"
