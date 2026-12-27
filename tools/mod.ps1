<#
.SYNOPSIS
    Умный менеджер мода RoadCraft Route Autopilot.
.EXAMPLE
    powershell -File tools/mod.ps1 status
    powershell -File tools/mod.ps1 check
    powershell -File tools/mod.ps1 install
    powershell -File tools/mod.ps1 uninstall
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("status", "check", "install", "update", "uninstall", "restore")]
    [string]$Action = "status",
    [string]$GameDir = "",
    [switch]$Force
)

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$script = Join-Path $PSScriptRoot "mod_manager.py"
$argsList = @("-I", $script, $Action)
if ($GameDir) { $argsList += @("--game", $GameDir) }
if ($Force) { $argsList += "--force" }

& python @argsList
exit $LASTEXITCODE
