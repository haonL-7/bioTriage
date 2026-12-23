#requires -Version 5.1
<#
  Baiwen Desktop bootstrap (Windows)
  - finds Python 3.11 or 3.12
  - creates a venv at %USERPROFILE%\.baiwen-desktop\venv
  - installs arc-state (the "state" CLI) + huggingface_hub
  - downloads the SE-600M model from Hugging Face (hf-mirror fallback)
  Usage: powershell -ExecutionPolicy Bypass -File install.ps1
  Optional: -DryRun  (only check Python, install nothing)
            -ModelDir <path>
#>
param(
  [switch]$DryRun,
  [string]$ModelDir = ""
)

$ErrorActionPreference = "Stop"

$HomeDir = $env:USERPROFILE
if ([string]::IsNullOrEmpty($HomeDir)) { $HomeDir = $env:HOME }
if ([string]::IsNullOrEmpty($HomeDir)) { $HomeDir = [Environment]::GetFolderPath("UserProfile") }
$Root  = Join-Path $HomeDir ".baiwen-desktop"
$Venv  = Join-Path $Root "venv"
$Model = if ($ModelDir -ne "") { $ModelDir } else { Join-Path $Root "SE-600M" }

Write-Host ""
Write-Host "Baiwen Desktop - SE-600M (Arc Institute State) " -ForegroundColor Cyan
Write-Host "https://github.com/arcinstitute/state  (CC BY-NC-SA 4.0, non-commercial)"
Write-Host ""

function Find-Python {
  $cands = @("py -3.12", "py -3.11", "python", "python3")
  foreach ($c in $cands) {
    $parts = $c.Split(" ")
    $exe = $parts[0]
    $pre = @()
    if ($parts.Length -gt 1) { $pre = @($parts[1]) }
    try {
      $out = & $exe @($pre + @("-c", "import sys; print('%d.%d' % sys.version_info[:2])")) 2>$null
      if ($LASTEXITCODE -eq 0) {
        $v = ($out | Out-String).Trim()
        if ($v -eq "3.11" -or $v -eq "3.12") {
          return @{ Exe = $exe; Pre = $pre; Version = $v }
        }
      }
    } catch { }
  }
  return $null
}

$py = Find-Python
if ($null -eq $py) {
  Write-Host "Python 3.11 or 3.12 was not found." -ForegroundColor Yellow
  Write-Host "Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this script again."
  Write-Host "Note: arc-state requires Python >= 3.11 and < 3.13; 3.13/3.14 will not work."
  exit 1
}
Write-Host ("Python " + $py.Version + " found (" + $py.Exe + " " + ($py.Pre -join " ") + ")")
if ($DryRun) { Write-Host "DryRun: Python OK, nothing installed."; exit 0 }

if (-not (Test-Path $Venv)) {
  Write-Host "Creating venv: $Venv"
  & $py.Exe @($py.Pre + @("-m", "venv", $Venv))
}
$venvPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
  Write-Host "venv python not found: $venvPy" -ForegroundColor Red
  exit 1
}

Write-Host ""
Write-Host "Installing arc-state + huggingface_hub (this pulls torch and can take a few minutes)..." -ForegroundColor Cyan
& $venvPy -m pip install --upgrade pip
$installed = $false
try {
  & $venvPy -m pip install --upgrade arc-state huggingface_hub
  if ($LASTEXITCODE -eq 0) { $installed = $true }
} catch { }
if (-not $installed) {
  Write-Host "Retrying with the Tsinghua PyPI mirror..." -ForegroundColor Yellow
  & $venvPy -m pip install --upgrade -i https://pypi.tuna.tsinghua.edu.cn/simple arc-state huggingface_hub
  if ($LASTEXITCODE -ne 0) {
    Write-Host "pip install failed. Check your network and try again." -ForegroundColor Red
    exit 1
  }
}

Write-Host ""
Write-Host "Downloading SE-600M into $Model (about 3 GB)..." -ForegroundColor Cyan
$env:BAIWEN_MODEL_DIR = $Model
$dl = "import os; from huggingface_hub import snapshot_download; print(snapshot_download('arcinstitute/SE-600M', local_dir=os.environ['BAIWEN_MODEL_DIR']))"
try {
  & $venvPy -c $dl
  if ($LASTEXITCODE -ne 0) { throw "huggingface failed" }
} catch {
  Write-Host "Retrying via hf-mirror.com..." -ForegroundColor Yellow
  $env:HF_ENDPOINT = "https://hf-mirror.com"
  & $venvPy -c $dl
  if ($LASTEXITCODE -ne 0) {
    Write-Host "Model download failed. You can download arcinstitute/SE-600M manually into:" -ForegroundColor Red
    Write-Host "  $Model"
    exit 1
  }
}

$stateExe = Join-Path $Venv "Scripts\state.exe"
Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "  state CLI : $stateExe"
Write-Host "  model     : $Model"
Write-Host ""
Write-Host "Embed a dataset (.h5ad):"
Write-Host ('  "' + $stateExe + '" emb transform --model-folder "' + $Model + '" --input X.h5ad --output Y.h5ad')
Write-Host ""
Write-Host "Tip: open a new terminal and add $Venv\Scripts to PATH to just type 'state ...'."
