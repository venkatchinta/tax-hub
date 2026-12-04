<#
.SYNOPSIS
  Launch or test Tax Document Hub locally using the project's .venv Python.

.EXAMPLE
  .\scripts\start.ps1 -LMStudio
  .\scripts\start.ps1 -TestOnly
#>
[CmdletBinding()]
param(
    [switch]$LMStudio,
    [switch]$Ollama,
    [switch]$TestOnly,
    [switch]$BuildOnly
)

$ErrorActionPreference = "Stop"

$repoDir = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $repoDir ".venv\Scripts\python.exe"

if (-not (Get-Command npm -ErrorAction SilentlyContinue) -and (Test-Path "C:\Program Files\nodejs\npm.cmd")) {
    $env:Path = "C:\Program Files\nodejs;$env:Path"
}

if (-not (Test-Path $venvPython)) {
    Write-Host "Virtual environment not found at $venvPython. Run .\scripts\setup.ps1 first." -ForegroundColor Yellow
    exit 1
}

$env:TAXHUB_PYTHON = $venvPython

if ($LMStudio) {
    $env:TAXHUB_LLM_PRESET = "lmstudio"
    $env:TAXHUB_LLM_PROVIDER = "openai_compatible"
    $env:TAXHUB_LLM_BASE_URL = "http://127.0.0.1:1234/v1"
    Write-Host "Defaulting model backend to LM Studio (http://127.0.0.1:1234/v1) if no saved DB config exists." -ForegroundColor Cyan
} elseif ($Ollama) {
    $env:TAXHUB_LLM_PRESET = "ollama"
    $env:TAXHUB_LLM_PROVIDER = "ollama"
    $env:TAXHUB_LLM_BASE_URL = "http://127.0.0.1:11434"
}

Push-Location $repoDir
try {
    if ($TestOnly) {
        & $venvPython (Join-Path $repoDir "scripts\privacy_check.py") --mode repo --repo $repoDir
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $venvPython -m pytest (Join-Path $repoDir "python\tests") -q
        exit $LASTEXITCODE
    }

    if ($BuildOnly) {
        & npm run build:renderer
        exit $LASTEXITCODE
    }

    # Ensure Electron binary was downloaded (newer npm skips postinstall scripts by default).
    $electronPathTxt = Join-Path $repoDir "node_modules\electron\path.txt"
    $electronInstaller = Join-Path $repoDir "node_modules\electron\install.js"
    if (-not (Test-Path $electronPathTxt) -and (Test-Path $electronInstaller)) {
        Write-Host "Downloading Electron desktop runtime binary (one-time)..." -ForegroundColor Cyan
        & node $electronInstaller
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    Write-Host "Starting Tax Document Hub (Python: $venvPython)..." -ForegroundColor Green
    & npm run dev
} finally {
    Pop-Location
}
