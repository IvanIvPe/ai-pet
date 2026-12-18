<#
  Restart Otto, for example after pulling new code. Run from any PowerShell:
    powershell -ExecutionPolicy Bypass -File deploy\windows\restart.ps1

  No administrator rights needed: it asks the running Otto to restart himself
  (data\restart.request), and data\run-otto.cmd starts him again with the
  current code. If he is not running, it starts his task. Only if he does not
  answer (an Otto from before this feature) does it fall back to stopping him
  as administrator, which asks for a Yes on this PC.
#>
param([int]$WaitSeconds = 240)

$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Request = Join-Path $Repo "data\restart.request"
$task = Get-ScheduledTask -TaskName "Otto" -ErrorAction SilentlyContinue
if (-not $task) {
    Write-Host "Otto is not installed. Run install.ps1 first."
    exit 1
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if ($task.State -ne "Running") {
    Start-ScheduledTask -TaskName "Otto"
    Write-Host "  Otto was not running; started him."
    exit 0
}

if (-not $isAdmin) {
    # Count before asking: he can be back within a second of taking the request.
    $log = Join-Path $Repo "data\otto.log"
    $before = @(Get-Content $log -Encoding UTF8 | Select-String "wakes up").Count
    Set-Content -Path $Request -Value "restart" -Encoding ASCII
    Write-Host "  Asked Otto to restart; waiting for him to notice (he finishes a thought first)..."
    $deadline = (Get-Date).AddSeconds(60)
    while ((Test-Path $Request) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1 }
    if (-not (Test-Path $Request)) {
        $deadline = (Get-Date).AddSeconds($WaitSeconds)
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Seconds 2
            if (@(Get-Content $log -Encoding UTF8 | Select-String "wakes up").Count -gt $before) {
                Write-Host "  Otto restarted with the current code."
                exit 0
            }
        }
        Write-Host "  Otto took the request but has not come back yet. Look at data\otto.log."
        exit 1
    }
    Remove-Item $Request -ErrorAction SilentlyContinue
    Write-Host "  This Otto is too old to restart himself; stopping him needs administrator rights."
    Start-Process powershell -Verb RunAs -Wait -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"")
    exit
}

. (Join-Path $PSScriptRoot "common.ps1")
Stop-Otto
Start-Sleep -Seconds 2
Start-ScheduledTask -TaskName "Otto"
Write-Host "  Otto is starting again. Log: data\otto.log"
Start-Sleep -Seconds 3
