<#
.SYNOPSIS
    Build ScreenWatcher.exe for Windows 10/11 with PyInstaller.

.DESCRIPTION
    Creates/uses .venv, installs ScreenWatcher with build dependencies, generates
    icons if missing and produces dist\ScreenWatcher\ScreenWatcher.exe (onedir).

.PARAMETER BundleTesseract
    Copy an installed Tesseract (default: $env:ProgramFiles\Tesseract-OCR) into the
    bundle so end users do not need to install it separately.

.PARAMETER TesseractDir
    Override the Tesseract directory used with -BundleTesseract.

.PARAMETER Zip
    Also create dist\ScreenWatcher-<version>-windows.zip.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -BundleTesseract -Zip
#>
[CmdletBinding()]
param(
    [switch]$BundleTesseract,
    [string]$TesseractDir = "",
    [switch]$Zip,
    [string]$Python = ""
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Root = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $Root

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

function Find-Python {
    if ($Python) { return $Python }
    foreach ($candidate in @('py', 'python', 'python3')) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) {
            if ($candidate -eq 'py') { return 'py -3' }
            return $cmd.Source
        }
    }
    throw 'Python 3.12+ was not found on PATH. Install it from https://www.python.org/downloads/ or pass -Python.'
}

$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPython)) {
    $base = Find-Python
    Write-Host '==> Creating virtual environment (.venv)'
    if ($base -eq 'py -3') {
        Invoke-Checked 'py' @('-3', '-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
        Invoke-Checked 'py' @('-3', '-m', 'venv', '.venv')
    } else {
        Invoke-Checked $base @('-c', 'import sys; assert sys.version_info >= (3, 12), sys.version')
        Invoke-Checked $base @('-m', 'venv', '.venv')
    }
}

Write-Host '==> Installing ScreenWatcher and build dependencies'
Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--upgrade', 'pip')
Invoke-Checked $VenvPython @('-m', 'pip', 'install', '-e', '.[dev]')

if (-not (Test-Path 'packaging\ScreenWatcher.ico') -or -not (Test-Path 'src\screenwatcher\resources\icon.png')) {
    Write-Host '==> Generating icons'
    Invoke-Checked $VenvPython @('scripts\generate_icons.py')
}

if ($BundleTesseract) {
    if (-not $TesseractDir) { $TesseractDir = Join-Path $env:ProgramFiles 'Tesseract-OCR' }
    if (-not (Test-Path (Join-Path $TesseractDir 'tesseract.exe'))) {
        throw "Tesseract not found in '$TesseractDir'. Run scripts\install_tesseract_windows.ps1 or pass -TesseractDir."
    }
    $env:SCREENWATCHER_BUNDLE_TESSERACT = $TesseractDir
    Write-Host "==> Bundling Tesseract from $TesseractDir"
} else {
    Remove-Item Env:SCREENWATCHER_BUNDLE_TESSERACT -ErrorAction SilentlyContinue
}

$Version = (& $VenvPython -c 'import screenwatcher; print(screenwatcher.__version__)').Trim()
Write-Host "==> Building ScreenWatcher $Version with PyInstaller"
foreach ($path in @('build\screenwatcher', 'dist\ScreenWatcher')) {
    if (Test-Path $path) { Remove-Item -Recurse -Force $path }
}
Invoke-Checked $VenvPython @('-m', 'PyInstaller', '--noconfirm', '--clean', 'packaging\screenwatcher.spec')

$Exe = Join-Path $Root 'dist\ScreenWatcher\ScreenWatcher.exe'
if (-not (Test-Path $Exe)) { throw "Build failed: $Exe was not created" }

Write-Host '==> Verifying the bundle starts (self-test, 120 s timeout)'
$proc = Start-Process -FilePath $Exe -ArgumentList '--self-test' -PassThru -NoNewWindow
$null = $proc.Handle  # cache the handle so ExitCode is available after exit
if (-not $proc.WaitForExit(120000)) {
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    Write-Warning 'Self-test did not finish within 120 s'
} elseif ($proc.ExitCode -ne 0) {
    Write-Warning "Self-test exited with code $($proc.ExitCode)"
}

if ($Zip) {
    $ZipPath = Join-Path $Root "dist\ScreenWatcher-$Version-windows.zip"
    if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
    Compress-Archive -Path (Join-Path $Root 'dist\ScreenWatcher') -DestinationPath $ZipPath
    Write-Host "Archive: $ZipPath"
}

$SizeMB = [math]::Round(((Get-ChildItem -Recurse (Join-Path $Root 'dist\ScreenWatcher') | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host ''
Write-Host "Built: $Exe ($SizeMB MB folder)"
