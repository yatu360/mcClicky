<#
.SYNOPSIS
    Set up a ScreenWatcher development environment on Windows.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup_dev.ps1
#>
[CmdletBinding()]
param([string]$Python = "")

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $Root

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPython)) {
    Write-Host '==> Creating virtual environment (.venv)'
    if ($Python) {
        Invoke-Checked $Python @('-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
        Invoke-Checked $Python @('-m', 'venv', '.venv')
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        Invoke-Checked 'py' @('-3', '-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
        Invoke-Checked 'py' @('-3', '-m', 'venv', '.venv')
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        Invoke-Checked 'python' @('-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
        Invoke-Checked 'python' @('-m', 'venv', '.venv')
    } else {
        throw 'Python 3.12+ was not found. Install it from https://www.python.org/downloads/ or pass -Python.'
    }
}

Write-Host '==> Installing ScreenWatcher in editable mode with development extras'
Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--upgrade', 'pip')
Invoke-Checked $VenvPython @('-m', 'pip', 'install', '-e', '.[dev]')

$tesseract = Get-Command tesseract -ErrorAction SilentlyContinue
$defaultTesseract = Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe'
if ($tesseract -or (Test-Path $defaultTesseract)) {
    Write-Host '==> Tesseract found.'
} else {
    Write-Host '==> Tesseract not found. Install it with:'
    Write-Host '      powershell -ExecutionPolicy Bypass -File scripts\install_tesseract_windows.ps1'
}

Write-Host ''
Write-Host 'Development environment ready.'
Write-Host '  Run the app:    .venv\Scripts\python -m screenwatcher'
Write-Host '  Run tests:      .venv\Scripts\python -m pytest'
Write-Host '  Lint / format:  .venv\Scripts\ruff check . ; .venv\Scripts\ruff format .'
Write-Host '  Build the exe:  powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -BundleTesseract'
