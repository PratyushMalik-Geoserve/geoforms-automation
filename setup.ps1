<#
.SYNOPSIS
    One-shot project setup for a new user on Windows.

.DESCRIPTION
    - Creates (or reuses) a Python virtual environment in .\.venv
    - Installs dependencies from requirements.txt
    - Copies .env.example -> .env and config/credential templates if missing
    - Creates the runtime data/ and output/ folders
    Run this once after cloning the repo.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup.ps1

.NOTES
    If your team standardises on the existing conda "misc" env instead of a venv,
    skip the venv creation and just run:  pip install -r requirements.txt
#>
param(
    [string]$Python = "python",        # or a full path, e.g. C:\Users\me\miniconda3\envs\misc\python.exe
    [switch]$UseConda                   # if set, install into the CURRENT conda env instead of a venv
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Write-Host "=== GeoForms Automation setup ===" -ForegroundColor Cyan

# 1. Python environment
if (-not $UseConda) {
    if (-not (Test-Path ".\.venv")) {
        Write-Host "Creating virtual environment .\.venv ..." -ForegroundColor Yellow
        & $Python -m venv .venv
    }
    $Py = ".\.venv\Scripts\python.exe"
} else {
    Write-Host "Using current conda/Python environment." -ForegroundColor Yellow
    $Py = $Python
}

Write-Host "Upgrading pip and installing dependencies ..." -ForegroundColor Yellow
& $Py -m pip install --upgrade pip
& $Py -m pip install -r requirements.txt

# 2. Config / credential templates
function Copy-IfMissing($src, $dst) {
    if ((Test-Path $src) -and -not (Test-Path $dst)) {
        Copy-Item $src $dst
        Write-Host "  created $dst  (edit this!)" -ForegroundColor Green
    }
}
Copy-IfMissing ".env.example" ".env"
Copy-IfMissing "config\settings.example.yaml" "config\settings.yaml"
Copy-IfMissing "credentials\delta_sharing_profile.example.json" "credentials\delta_sharing_profile.json"

# 3. Runtime folders
New-Item -ItemType Directory -Force -Path "data"   | Out-Null
New-Item -ItemType Directory -Force -Path "output" | Out-Null

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Cyan
Write-Host "Next steps:" -ForegroundColor Cyan
Write-Host "  1. Edit .env                     (Graph credentials, DRY_RUN)"
Write-Host "  2. Edit credentials\delta_sharing_profile.json   (Databricks token)"
Write-Host "  3. Review config\settings.yaml and config\vessels\*.yaml"
Write-Host "  4. Test a dry run:"
Write-Host "       $Py -m geoforms run --vessel eagle_passos --report noon --date 2026-07-14 --dry-run" -ForegroundColor Gray
