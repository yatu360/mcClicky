<#
.SYNOPSIS
    Install the Tesseract OCR engine on Windows (UB Mannheim build) using winget.

.DESCRIPTION
    ScreenWatcher looks for Tesseract in "C:\Program Files\Tesseract-OCR"
    automatically. If winget is unavailable, the script prints manual
    download instructions.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_tesseract_windows.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$DownloadUrl = 'https://github.com/UB-Mannheim/tesseract/wiki'
$Expected = Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe'

if (Test-Path $Expected) {
    Write-Host "Tesseract is already installed: $Expected"
    & $Expected --version
    exit 0
}

$winget = Get-Command winget -ErrorAction SilentlyContinue
if (-not $winget) {
    Write-Warning 'winget is not available on this system.'
    Write-Host "Download and run the Tesseract installer from: $DownloadUrl"
    Write-Host "Install to the default location ($([System.IO.Path]::GetDirectoryName($Expected)))."
    exit 1
}

Write-Host '==> Installing Tesseract (UB-Mannheim.TesseractOCR) with winget'
& winget install --id UB-Mannheim.TesseractOCR -e --accept-source-agreements --accept-package-agreements
if ($LASTEXITCODE -ne 0) {
    Write-Warning "winget exited with code $LASTEXITCODE."
    Write-Host "If the installation failed, download the installer manually from: $DownloadUrl"
    exit $LASTEXITCODE
}

if (Test-Path $Expected) {
    Write-Host "Installed: $Expected"
    & $Expected --version
} else {
    Write-Warning "Tesseract was installed but not found at $Expected."
    Write-Host 'Set its location in ScreenWatcher: Settings -> OCR -> Tesseract path.'
}
