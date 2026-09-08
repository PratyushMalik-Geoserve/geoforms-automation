<#
.SYNOPSIS
    Daily driver: fetch data and build/send reports for one or all vessels.
    Safe to run manually now; wire into Task Scheduler for automation later
    (see register_task.ps1). Exit code is non-zero if any report fails.

.PARAMETER Vessel   Vessel key, or "all" (default: all).
.PARAMETER Report   noon|arrival|departure|bunker|all (default: all).
.PARAMETER Date     YYYY-MM-DD | today | yesterday (default: from settings).
.PARAMETER Send     Actually send via Graph. Omit for a dry run (.eml only).
.PARAMETER NoFetch  Skip the data fetch (use already-downloaded CSVs).

.EXAMPLE
    # dry run for all vessels, noon report, using yesterday's data
    powershell -ExecutionPolicy Bypass -File scripts\run_daily.ps1

.EXAMPLE
    # live send for one vessel
    powershell -ExecutionPolicy Bypass -File scripts\run_daily.ps1 -Vessel eagle_passos -Send
#>
param(
    [string]$Vessel = "all",
    [string]$Report = "all",
    [string]$Date = "",
    [switch]$Send,
    [switch]$NoFetch
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

# Pick the interpreter: repo venv first, then the conda "misc" env, then PATH python.
$Py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "$env:USERPROFILE\miniconda3\envs\misc\python.exe" }
if (-not (Test-Path $Py)) { $Py = "python" }

# `poll` = process every NEW report since the last run (the trigger entry point).
# The fetch pulls only a hold_days+7 window (by ReportingTime) and sent_ids skips
# everything already delivered, so a daily run checks just the newest reports plus
# any still within the hold window. --fetch-ports refreshes the ports name table.
$argv = @("-m", "geoforms", "poll", "--vessel", $Vessel)
if (-not $NoFetch) { $argv += @("--fetch", "--fetch-ports") }
if ($Send)    { $argv += "--send" } else { $argv += "--dry-run" }

Write-Host "Running: $Py $($argv -join ' ')" -ForegroundColor Cyan
& $Py @argv
exit $LASTEXITCODE
