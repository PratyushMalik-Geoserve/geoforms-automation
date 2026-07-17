<#
.SYNOPSIS
    Register a Windows Scheduled Task that runs the daily pipeline.
    Run this once (as the user who owns the credentials) when you're ready to
    move from manual to automated. Until then, just run run_daily.ps1 by hand.

.PARAMETER Time   Daily run time, 24h "HH:mm" (default 13:30 — after noon reports land).
.PARAMETER Send   Register the task in LIVE send mode (default: dry run).
.PARAMETER TaskName  Scheduled task name (default: GeoFormsNoonAutomation).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Time 13:30 -Send
#>
param(
    [string]$Time = "13:30",
    [switch]$Send,
    [string]$TaskName = "GeoFormsNoonAutomation"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $Root "scripts\run_daily.ps1"

$inner = "-ExecutionPolicy Bypass -NoProfile -File `"$Runner`" -Vessel all -Report noon"
if ($Send) { $inner += " -Send" }

$action  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $inner -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)

# Runs whether or not the user is logged on; will prompt for the account password.
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -RunLevel Limited -Description "Daily GeoForms noon-report automation" -Force

Write-Host "Registered scheduled task '$TaskName' at $Time (mode: $(if($Send){'SEND'}else{'DRY-RUN'}))." -ForegroundColor Green
Write-Host "Review/modify in Task Scheduler. Remove with: Unregister-ScheduledTask -TaskName $TaskName" -ForegroundColor Gray
