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
    --paths (Join-Path $PSScriptRoot 'src') `
    --add-data "$PSScriptRoot\docker-manager.ps1;." `
    --distpath (Join-Path $PSScriptRoot 'dist') `
    --workpath (Join-Path $PSScriptRoot 'build') `
    (Join-Path $PSScriptRoot 'src\docker_manager\main.py')
if ($LASTEXITCODE -ne 0) {
    throw 'PyInstaller build failed.'
}

Write-Host "Release created: $(Join-Path $PSScriptRoot 'dist\DockerManager.exe')"
