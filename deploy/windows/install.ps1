<#
  Run Otto 24/7 on a Windows PC.

  What it does:
    - checks that Python 3.11+ and Ollama are installed, downloads the models
    - writes data\run-otto.cmd with your settings
    - adds two Task Scheduler tasks that start when Windows boots, even before
      anyone logs in: "Otto - Ollama" (the model server) and "Otto" (the town).
      Otto starts again by himself if he crashes or gets stuck, and backs up
      his data once a day (sim\backup.py).
    - opens the web port only for your home network and Tailscale
    - stops the PC from sleeping while it is plugged in
    - stops the Ollama tray app from starting a second server at login
      (undo with uninstall.ps1)

  Usage, in PowerShell started with "Run as administrator", from the repo folder:
    powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
    powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1 -Model qwen3:30b-a3b -Scale 2

  Let a faster computer (your laptop) do the thinking while it is on, and this PC
  take over when it is not:
    ... install.ps1 -ThinkOn http://my-laptop:11435
  -ThinkOnModel picks the model there (default qwen3:8b), -ThinkOnName its name on
  the page (default "laptop"). Run install.ps1 again without -ThinkOn to undo it.

  Logs: data\otto.log    Restart (after an update): deploy\windows\restart.ps1
#>
param(
    [string]$Model = "qwen3:8b",
    [string]$EmbedModel = "nomic-embed-text",
    [int]$Port = 8765,
    [double]$Scale = 5,
    [string]$ThinkOn = "",
    [string]$ThinkOnModel = "qwen3:8b",
    [string]$ThinkOnName = "laptop",
    [switch]$KeepOllamaTray,
    [switch]$KeepSleep
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common.ps1")
function Say($msg) { Write-Host "  $msg" }
function Step($msg) { Write-Host ""; Write-Host "== $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host ""; Write-Host "!! $msg" -ForegroundColor Red; exit 1 }

# ---------------------------------------------------------------- checks
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail "Start PowerShell with 'Run as administrator' and run this script again."
}

$Repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not (Test-Path (Join-Path $Repo "sim\run.py"))) { Fail "Could not find sim\run.py next to this script. Run it from the ai-pet folder." }
$Data = Join-Path $Repo "data"
New-Item -ItemType Directory -Force -Path $Data | Out-Null

Step "Looking for Python"
$Python = $null
foreach ($cand in @("py -3", "python")) {
    try {
        $exe = & cmd /c "$cand -c ""import sys; print(sys.executable)"" 2>nul"
        if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe.Trim())) { $Python = $exe.Trim(); break }
    } catch { }
}
if (-not $Python) { Fail "Python was not found. Install Python 3.12 from python.org (tick 'Add python.exe to PATH') and try again." }
if ($Python -like "*WindowsApps*") { Fail "This is the Microsoft Store Python ($Python). It cannot run as a background task. Install Python from python.org instead." }
$ver = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if ([version]$ver -lt [version]"3.11") { Fail "Python $ver is too old. Otto needs 3.11 or newer." }
Say "Python $ver at $Python"

Step "Looking for Ollama"
$Ollama = $null
$cmd = Get-Command ollama -ErrorAction SilentlyContinue
if ($cmd) { $Ollama = $cmd.Source }
elseif (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe") { $Ollama = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
if (-not $Ollama) { Fail "Ollama was not found. Install it from https://ollama.com/download and try again." }
Say "Ollama at $Ollama"

Step "Downloading the models (this can take a while the first time)"
try { Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 | Out-Null }
catch {
    Say "Starting the Ollama server for the download..."
    Start-Process -FilePath $Ollama -ArgumentList "serve" -WindowStyle Hidden
    Start-Sleep -Seconds 5
}
& $Ollama pull $Model
if ($LASTEXITCODE -ne 0) { Fail "Could not download $Model." }
& $Ollama pull $EmbedModel
if ($LASTEXITCODE -ne 0) { Fail "Could not download $EmbedModel." }

if ($ThinkOn) {
    Step "Checking the brain at $ThinkOn"
    try {
        $tags = Invoke-RestMethod -Uri "$($ThinkOn.TrimEnd('/'))/api/tags" -TimeoutSec 5
        $have = $tags.models | ForEach-Object { $_.name }
        if ($have -contains $ThinkOnModel -or $have -contains "${ThinkOnModel}:latest") { Say "$ThinkOnName answers and has $ThinkOnModel." }
        else { Say "$ThinkOnName answers, but $ThinkOnModel is not downloaded there yet (ollama pull $ThinkOnModel on it)." }
    } catch {
        Say "$ThinkOnName does not answer right now. That is fine: this PC thinks until it does."
        Say "On the laptop, start the gate: sh deploy/linux/install-lend.sh (README: 'Think on your laptop')."
    }
}

# ---------------------------------------------------------------- launcher
Step "Writing data\run-otto.cmd"
$Launcher = Join-Path $Data "run-otto.cmd"
$lines = @(
    "@echo off",
    "rem Written by deploy\windows\install.ps1. Run install.ps1 again to change these settings.",
    "cd /d ""$Repo""",
    "set OTTO_MODEL=$Model",
    "set OTTO_EMBED_MODEL=$EmbedModel",
    "set OTTO_KEEP_ALIVE=-1",
    $(if ($ThinkOn) { "set OTTO_BRAINS=$ThinkOnName=$ThinkOn#$ThinkOnModel,this PC=http://127.0.0.1:11434#$Model" }
      else { "set OTTO_BRAINS=" }),
    "set PYTHONUTF8=1",
    ":run",
    "rem keep the log from growing forever",
    "if exist data\otto.log for %%F in (data\otto.log) do if %%~zF GTR 20000000 move /y data\otto.log data\otto.old.log >nul",
    """$Python"" -m sim.run --host 0.0.0.0 --port $Port --scale $Scale < nul >> data\otto.log 2>&1",
    "rem 75 = Otto was asked to restart (data\restart.request) or his watchdog saw him stuck:",
    "rem start him again at once with the current code",
    "if %errorlevel%==75 goto run",
    "rem 0 = stopped on purpose. Anything else is a crash: start again after 30 s.",
    "rem (Task Scheduler's restart-on-failure does not react to an exit code.)",
    "if %errorlevel%==0 goto :eof",
    "ping -n 31 127.0.0.1 >nul",
    "goto run"
)
# cmd.exe reads a running .cmd file by position: stop Otto before rewriting it
Stop-Otto
Set-Content -Path $Launcher -Value $lines -Encoding ASCII
Say $Launcher

# ---------------------------------------------------------------- tasks
Step "Adding the startup tasks"
$user = "$env:USERDOMAIN\$env:USERNAME"
# S4U: runs at boot without anyone logged in, and without storing your password
$who = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew

Stop-Otto     # an Otto that is still running would keep the port and block the new one
foreach ($name in @("Otto - Ollama", "Otto")) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
    }
}

$ollamaAction = New-ScheduledTaskAction -Execute $Ollama -Argument "serve"
$ollamaTrigger = New-ScheduledTaskTrigger -AtStartup
Register-ScheduledTask -TaskName "Otto - Ollama" -Action $ollamaAction -Trigger $ollamaTrigger `
    -Principal $who -Settings $settings -Description "Model server for Otto (ai-pet)" | Out-Null
Say "Otto - Ollama: starts at boot"

$ottoAction = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c ""$Launcher""" -WorkingDirectory $Repo
$ottoTrigger = New-ScheduledTaskTrigger -AtStartup
$ottoTrigger.Delay = "PT1M"     # give Ollama a minute to come up
Register-ScheduledTask -TaskName "Otto" -Action $ottoAction -Trigger $ottoTrigger `
    -Principal $who -Settings $settings -Description "Otto of Lindenhollow (ai-pet)" | Out-Null
Say "Otto: starts one minute after boot, restarts if he stops"

if (-not $KeepOllamaTray) {
    $lnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Ollama.lnk"
    if (Test-Path $lnk) {
        Move-Item -Force $lnk "$lnk.disabled-by-otto"
        Say "Ollama tray app no longer starts at login (it would start a second server)."
    }
}

# ---------------------------------------------------------------- network
Step "Opening port $Port for your home network and Tailscale only"
Get-NetFirewallRule -DisplayName "Otto (Lindenhollow)" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "Otto (Lindenhollow)" -Direction Inbound -Action Allow -Protocol TCP `
    -LocalPort $Port -RemoteAddress @("LocalSubnet", "100.64.0.0/10") -Profile Any | Out-Null
Say "Allowed from: your local network and Tailscale (100.64.0.0/10)"

if (-not $KeepSleep) {
    Step "Keeping the PC awake while plugged in"
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    Say "Sleep and hibernate on mains power: never (the screen can still turn off)"
}

# ---------------------------------------------------------------- start
Step "Starting Otto now"
try { Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 | Out-Null; Say "Ollama is already running." }
catch { Start-ScheduledTask -TaskName "Otto - Ollama"; Start-Sleep -Seconds 5 }
Start-ScheduledTask -TaskName "Otto"
Start-Sleep -Seconds 6
try {
    Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 5 | Out-Null
    Say "Otto is up."
} catch {
    Say "Otto did not answer yet. Look at data\otto.log if this stays so."
}

$ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    Select-Object -ExpandProperty IPAddress
Write-Host ""
Write-Host "Done. Open Otto from another device:" -ForegroundColor Green
foreach ($ip in $ips) { Write-Host "  http://${ip}:$Port" }
Write-Host "  With Tailscale: http://$($env:COMPUTERNAME.ToLower()):$Port  (from any of your devices, anywhere)"
Write-Host ""
Write-Host "Log: $Data\otto.log"
