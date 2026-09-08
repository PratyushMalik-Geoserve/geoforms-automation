<#
.SYNOPSIS
    Excel-ingestion driver: fill + send GeoServe forms from filled-in workbooks in
    excel_new\. Standalone from the API path (run_daily.ps1). Processes every file
    waiting in the inbox and moves each to excel_ingested\ on a successful send.

.PARAMETER File   One workbook to ingest. Omit to process all of excel_new\.
.PARAMETER Send   Actually send via Graph. Omit for a dry run (.eml only).

.EXAMPLE
    # dry run over every file in excel_new\
    powershell -ExecutionPolicy Bypass -File scripts\run_excel.ps1

.EXAMPLE
    # live send for one file
    powershell -ExecutionPolicy Bypass -File scripts\run_excel.ps1 -File excel_new\Boyne.xlsx -Send
#>
param(
    [string]$File = "",
    [switch]$Send
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "$env:USERPROFILE\miniconda3\envs\misc\python.exe" }
if (-not (Test-Path $Py)) { $Py = "python" }

$argv = @("-m", "geoforms", "ingest")
if ($File) { $argv += @("--file", $File) } else { $argv += "--all" }
if ($Send) { $argv += "--send" } else { $argv += "--dry-run" }

Write-Host "Running: $Py $($argv -join ' ')" -ForegroundColor Cyan
& $Py @argv
exit $LASTEXITCODE
