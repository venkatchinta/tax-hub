<#
.SYNOPSIS
  One-command local setup & bootstrap script for Tax Document Hub (Windows).

.DESCRIPTION
  Installs missing prerequisites (Git, Node.js 20+ LTS, Python 3.12 via winget),
  clones or updates the Tax Document Hub repository, configures local privacy Git hooks,
  creates an isolated Python virtual environment (.venv), installs Python & Node/Electron
  dependencies, runs the privacy guardrail and test suite, and checks local model servers
  (LM Studio on 127.0.0.1:1234 and Ollama on 127.0.0.1:11434).

.EXAMPLE
  # Run inside an existing clone:
  powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

.EXAMPLE
  # Fresh machine install (auto-install prerequisites via winget, clone, test, and start with LM Studio):
  powershell -ExecutionPolicy Bypass -File .\setup.ps1 -TargetDir C:\dev\tax-hub -AutoInstall -Start -LMStudio
#>
[CmdletBinding()]
param(
    [string]$RepoUrl = "https://github.com/venkatchinta/tax-hub.git",
    [string]$TargetDir = "",
    [switch]$AutoInstall,
    [switch]$Update,
    [switch]$SkipTests,
    [switch]$Start,
    [switch]$LMStudio
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$msg) {
    Write-Host ""
    Write-Host "==> $msg" -ForegroundColor Cyan
}

function Write-Ok([string]$msg) {
    Write-Host "  [OK] $msg" -ForegroundColor Green
}

function Write-Warn([string]$msg) {
    Write-Host "  [WARN] $msg" -ForegroundColor Yellow
}

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machinePath;$userPath"
}

function Add-DirToPath([string]$ExePath) {
    if (-not $ExePath) { return }
    $dir = Split-Path -Parent $ExePath
    if ($dir -and ($env:Path -split ';' | Where-Object { $_.TrimEnd('\') -ieq $dir.TrimEnd('\') }).Count -eq 0) {
        $env:Path = "$dir;$env:Path"
    }
}

function Install-WingetPackage([string]$PackageId, [string]$DisplayName) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "$DisplayName is required, and winget is not available. Please install $DisplayName manually and re-run."
    }
    if (-not $AutoInstall) {
        $reply = Read-Host "$DisplayName is not installed. Install via winget now? [Y/n]"
        if ($reply -and $reply.Trim().ToLower() -notin @("y", "yes")) {
            throw "Aborted: $DisplayName is required."
        }
    }
    Write-Host "  Installing $DisplayName ($PackageId) via winget..."
    & winget install --id $PackageId --exact --source winget --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "winget failed to install $DisplayName (exit code $LASTEXITCODE)."
    }
    Refresh-SessionPath
}

function Find-WorkingGit {
    $candidates = @(
        "git",
        "C:\Program Files\Git\cmd\git.exe",
        "C:\Program Files (x86)\Git\cmd\git.exe"
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd) {
            try {
                $ver = & $cmd.Source --version 2>$null
                if ($LASTEXITCODE -eq 0 -and $ver) { return $cmd.Source }
            } catch {}
        }
    }
    return $null
}

function Find-WorkingNode {
    $candidates = @(
        "node",
        "C:\Program Files\nodejs\node.exe"
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd) {
            try {
                $ver = (& $cmd.Source -v 2>$null).Trim()
                if ($LASTEXITCODE -eq 0 -and $ver -match '^v(\d+)\.') {
                    $major = [int]$Matches[1]
                    if ($major -ge 20) { return @{ Path = $cmd.Source; Version = $ver } }
                }
            } catch {}
        }
    }
    return $null
}

function Find-WorkingNpm {
    $candidates = @(
        "npm.cmd",
        "npm",
        "C:\Program Files\nodejs\npm.cmd"
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

function Test-RealPython([string]$ExePath, [string[]]$PrefixArgs = @()) {
    try {
        $args = @($PrefixArgs + @("-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"))
        $out = & $ExePath @args 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -match '^(\d+)\.(\d+)\.(\d+)$') {
            $major = [int]$Matches[1]
            $minor = [int]$Matches[2]
            if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 11)) {
                return @{ Exe = $ExePath; Prefix = $PrefixArgs; Version = $out.Trim() }
            }
        }
    } catch {}
    return $null
}

function Find-WorkingPython {
    # Skip Microsoft Store App Execution Alias stubs by verifying execution + version >= 3.11.
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($tag in @("-3.12", "-3.11", "-3")) {
            $found = Test-RealPython $pyLauncher.Source @($tag)
            if ($found) { return $found }
        }
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") {
            $found = Test-RealPython $cmd.Source
            if ($found) { return $found }
        }
    }
    # Scan standard user/machine Python install roots after a fresh winget install.
    $roots = @(
        "$env:LocalAppData\Programs\Python\Python312\python.exe",
        "$env:LocalAppData\Programs\Python\Python311\python.exe",
        "$env:LocalAppData\Programs\Python\Python313\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe"
    )
    foreach ($path in $roots) {
        if (Test-Path $path) {
            $found = Test-RealPython $path
            if ($found) { return $found }
        }
    }
    return $null
}

# ---- 1. Prerequisites --------------------------------------------------

Write-Step "Checking prerequisites (Git, Node.js 20+, Python 3.11+)"

$gitExe = Find-WorkingGit
if (-not $gitExe) {
    Install-WingetPackage "Git.Git" "Git"
    $gitExe = Find-WorkingGit
    if (-not $gitExe) { throw "Git was installed but not yet found in PATH. Open a new PowerShell window and re-run." }
}
Add-DirToPath $gitExe
Write-Ok "Git: $(& $gitExe --version)"

$nodeInfo = Find-WorkingNode
if (-not $nodeInfo) {
    Install-WingetPackage "OpenJS.NodeJS.LTS" "Node.js LTS (20+)"
    $nodeInfo = Find-WorkingNode
    if (-not $nodeInfo) { throw "Node.js was installed but not yet found in PATH. Open a new PowerShell window and re-run." }
}
Add-DirToPath $nodeInfo.Path
$npmExe = Find-WorkingNpm
if (-not $npmExe) { throw "npm not found alongside Node.js. Open a new PowerShell window and re-run." }
Add-DirToPath $npmExe
Write-Ok "Node.js: $($nodeInfo.Version)"

$pyInfo = Find-WorkingPython
if (-not $pyInfo) {
    Install-WingetPackage "Python.Python.3.12" "Python 3.12"
    $pyInfo = Find-WorkingPython
    if (-not $pyInfo) { throw "Python 3.12 was installed but not yet found in PATH. Open a new PowerShell window and re-run." }
}
Add-DirToPath $pyInfo.Exe
Write-Ok "Python: $($pyInfo.Version) ($($pyInfo.Exe))"

# ---- 2. Clone or locate repository ------------------------------------

Write-Step "Preparing Tax Document Hub repository"

$repoDir = ""
if ($TargetDir) {
    $repoDir = [System.IO.Path]::GetFullPath($TargetDir)
} else {
    $scriptRoot = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { (Get-Location).Path }
    if ((Test-Path (Join-Path $scriptRoot "package.json")) -and (Test-Path (Join-Path $scriptRoot "python\server.py"))) {
        $repoDir = $scriptRoot
    } elseif ((Test-Path ".\package.json") -and (Test-Path ".\python\server.py")) {
        $repoDir = (Get-Location).Path
    } else {
        $repoDir = Join-Path (Get-Location).Path "tax-hub"
    }
}

if (-not (Test-Path (Join-Path $repoDir ".git"))) {
    Write-Host "  Cloning $RepoUrl into $repoDir..."
    & $gitExe clone $RepoUrl $repoDir
    if ($LASTEXITCODE -ne 0) { throw "git clone failed." }
    Write-Ok "Cloned into $repoDir"
} else {
    Write-Ok "Using existing repository at $repoDir"
    if ($Update) {
        Write-Host "  Pulling latest changes (fast-forward only)..."
        & $gitExe -C $repoDir pull --ff-only
        if ($LASTEXITCODE -ne 0) { Write-Warn "Could not fast-forward pull; continuing with local working tree." }
    }
}

# ---- 3. Enable local privacy Git hooks --------------------------------

Write-Step "Configuring local privacy Git hooks"
& $gitExe -C $repoDir config core.hooksPath .githooks
Write-Ok "Enabled .githooks/pre-commit and .githooks/pre-push"

# ---- 4. Python virtual environment & packages -------------------------

Write-Step "Setting up isolated Python virtual environment (.venv)"
$venvDir = Join-Path $repoDir ".venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"

if (-not (Test-Path $venvPython)) {
    $venvArgs = @($pyInfo.Prefix + @("-m", "venv", $venvDir))
    & $pyInfo.Exe @venvArgs
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtual environment." }
}
Write-Ok "Virtual environment ready: $venvPython"

Write-Host "  Installing Python dependencies (python\requirements.txt)..."
& $venvPython -m pip install --upgrade pip --quiet
& $venvPython -m pip install -r (Join-Path $repoDir "python\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }
Write-Ok "Python dependencies installed"

# ---- 5. Node & Electron renderer dependencies -------------------------

Write-Step "Installing Node.js, Electron, and React renderer dependencies"
Push-Location $repoDir
try {
    & $npmExe install
    if ($LASTEXITCODE -ne 0) { throw "npm install failed." }

    # Newer npm releases (Node 24+/26+) skip dependency postinstall scripts by default,
    # and Node 26+ hits a stream bug in extract-zip@2 where install.js downloads the zip
    # to cache but exits before extracting. Fall back to Python zipfile extraction if needed.
    $electronPathTxt = Join-Path $repoDir "node_modules\electron\path.txt"
    $electronDistDir = Join-Path $repoDir "node_modules\electron\dist"
    $electronInstaller = Join-Path $repoDir "node_modules\electron\install.js"
    if (-not (Test-Path $electronPathTxt) -and (Test-Path $electronInstaller)) {
        Write-Host "  Downloading Electron desktop runtime binary..."
        & $nodeInfo.Path $electronInstaller
        if ($LASTEXITCODE -ne 0) { throw "Electron binary download failed." }
        if (-not (Test-Path $electronPathTxt)) {
            $cacheRoot = Join-Path $env:LOCALAPPDATA "electron\Cache"
            $cachedZip = if (Test-Path $cacheRoot) {
                Get-ChildItem $cacheRoot -Recurse -Filter "electron-v*-win32-*.zip" -ErrorAction SilentlyContinue |
                    Sort-Object LastWriteTime -Descending | Select-Object -First 1
            } else { $null }
            if (-not $cachedZip) {
                throw "Electron install.js did not produce path.txt and no cached zip was found."
            }
            Write-Host "  Extracting cached Electron archive with Python zipfile..."
            & $venvPython -c "import zipfile, pathlib, sys; z = zipfile.ZipFile(sys.argv[1]); z.extractall(sys.argv[2]); pathlib.Path(sys.argv[3]).write_text('electron.exe', encoding='utf-8')" $cachedZip.FullName $electronDistDir $electronPathTxt
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $electronPathTxt)) {
                throw "Failed to extract Electron binary archive."
            }
        }
    }

    $esbuildInstaller = Join-Path $repoDir "renderer\node_modules\esbuild\install.js"
    if (Test-Path $esbuildInstaller) {
        & $nodeInfo.Path $esbuildInstaller 2>$null
    }

    Write-Ok "Node & renderer dependencies installed"
} finally {
    Pop-Location
}

# ---- 6. Privacy scan & local test suite -------------------------------

Write-Step "Running privacy guardrail and Python test suite"
& $venvPython (Join-Path $repoDir "scripts\privacy_check.py") --mode repo --repo $repoDir
if ($LASTEXITCODE -ne 0) { throw "Privacy check failed." }
Write-Ok "Privacy guardrail passed"

if (-not $SkipTests) {
    & $venvPython -m pytest (Join-Path $repoDir "python\tests") -q
    if ($LASTEXITCODE -ne 0) { throw "pytest reported failures." }
    Write-Ok "All local Python tests passed"
} else {
    Write-Warn "Skipped pytest (-SkipTests)"
}

# ---- 7. Probe local open-model servers (loopback only) ----------------

Write-Step "Checking local open-model servers (127.0.0.1 only)"
$foundServer = $false

try {
    $lms = Invoke-RestMethod -Uri "http://127.0.0.1:1234/v1/models" -TimeoutSec 2 -ErrorAction Stop
    $count = if ($lms.data) { $lms.data.Count } else { 0 }
    Write-Ok "LM Studio reachable at http://127.0.0.1:1234/v1 ($count model(s) loaded)"
    $foundServer = $true
} catch {
    Write-Host "  LM Studio not currently listening on http://127.0.0.1:1234/v1"
}

try {
    $ol = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 -ErrorAction Stop
    $count = if ($ol.models) { $ol.models.Count } else { 0 }
    Write-Ok "Ollama reachable at http://127.0.0.1:11434 ($count model(s) installed)"
    $foundServer = $true
} catch {
    Write-Host "  Ollama not currently listening on http://127.0.0.1:11434"
}

if (-not $foundServer) {
    Write-Warn "No local model server is running yet. Start LM Studio (Local Server on port 1234) or Ollama before extracting documents."
}

# ---- 8. Summary / optional launch -------------------------------------

Write-Host ""
Write-Host "Setup complete! To launch Tax Document Hub anytime:" -ForegroundColor Green
Write-Host "  cd `"$repoDir`""
Write-Host "  .\scripts\start.ps1 -LMStudio    # start configured for LM Studio (:1234/v1)"
Write-Host "  .\scripts\start.ps1              # start with saved / default model settings"
Write-Host ""

if ($Start) {
    $startScript = Join-Path $repoDir "scripts\start.ps1"
    if ($LMStudio) {
        & $startScript -LMStudio
    } else {
        & $startScript
    }
}
