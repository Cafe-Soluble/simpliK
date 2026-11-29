param(
    [string]$Destination = "$env:LOCALAPPDATA\SimpliK",
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"
$url = "https://github.com/Cafe-Soluble/simpliK/releases/latest/download/SimpliK.exe"
$exe = Join-Path $Destination "SimpliK.exe"

New-Item -ItemType Directory -Force -Path $Destination | Out-Null
Write-Host "Telechargement de SimpliK..."
Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
Write-Host "Installe dans $exe"
if (-not $NoLaunch) {
    Start-Process -FilePath $exe -WorkingDirectory $Destination
}
