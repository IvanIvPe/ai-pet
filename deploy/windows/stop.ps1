<#
  Switch Otto off. Run from any PowerShell:
    powershell -ExecutionPolicy Bypass -File deploy\windows\stop.ps1

  No administrator rights needed: it asks the running Otto to stop himself
  (data\stop.request). He finishes his thought, saves and ends. restart.ps1
  starts him again, and so does the next boot of this PC.
#>
param([int]$WaitSeconds = 240)

$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Request = Join-Path $Repo "data\stop.request"
$task = Get-ScheduledTask -TaskName "Otto" -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Host "Otto is not installed."
    exit 1
}
if ($task.State -ne "Running") {
    Write-Host "  Otto is already off."
    exit 0
}

Set-Content -Path $Request -Value "stop" -Encoding ASCII
Write-Host "  Asked Otto to stop; waiting for him (he finishes a thought first)..."
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 1
    if ((Get-ScheduledTask -TaskName "Otto").State -ne "Running") {
        Write-Host "  Otto is off. Start him again with deploy\windows\restart.ps1"
        exit 0
    }
}
# Do not leave the request behind: he would stop later, when nobody expects it.
Remove-Item $Request -ErrorAction SilentlyContinue
Write-Host "  Otto did not stop. Look at data\otto.log."
exit 1
