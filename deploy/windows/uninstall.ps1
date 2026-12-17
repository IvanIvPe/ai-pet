<#
  Undo install.ps1: removes the two startup tasks and the firewall rule, and
  lets the Ollama tray app start at login again. Otto's memories in data\ and
  the downloaded models are kept. Sleep settings are left as they are; change
  them in Settings > System > Power if you want sleep back.

  In PowerShell started with "Run as administrator":
    powershell -ExecutionPolicy Bypass -File deploy\windows\uninstall.ps1
#>
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")

Stop-Otto
foreach ($name in @("Otto", "Otto - Ollama")) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "  removed task: $name"
    }
}

Get-NetFirewallRule -DisplayName "Otto (Lindenhollow)" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Write-Host "  removed firewall rule"

$lnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Ollama.lnk"
if (Test-Path "$lnk.disabled-by-otto") {
    Move-Item -Force "$lnk.disabled-by-otto" $lnk
    Write-Host "  Ollama tray app starts at login again"
}
Write-Host "Done. Otto's memories are still in data\."
