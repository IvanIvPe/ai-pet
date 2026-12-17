<#
  Restart Otto, for example after pulling new code. Run from any PowerShell:
    powershell -ExecutionPolicy Bypass -File deploy\windows\restart.ps1
  It asks for administrator rights itself (click Yes), because the running
  Otto belongs to the startup task and a normal user cannot stop it.
#>
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process powershell -Verb RunAs -Wait -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    exit
}

. (Join-Path $PSScriptRoot "common.ps1")
if (-not (Get-ScheduledTask -TaskName "Otto" -ErrorAction SilentlyContinue)) {
    Write-Host "Otto is not installed. Run install.ps1 first."
    Start-Sleep -Seconds 5
    exit 1
}
Stop-Otto
Start-Sleep -Seconds 2
Start-ScheduledTask -TaskName "Otto"
Write-Host "  Otto is starting again. Log: data\otto.log"
Start-Sleep -Seconds 3
