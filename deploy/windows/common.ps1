# Shared by install.ps1, uninstall.ps1 and restart.ps1 (dot-sourced).

# Stop-ScheduledTask only ends cmd.exe from run-otto.cmd; the python.exe it
# started keeps running, keeps port 8765 and makes the next start exit at once.
# So stop the task, then end every python process that runs sim.run.
function Stop-Otto {
    if (Get-ScheduledTask -TaskName "Otto" -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName "Otto" -ErrorAction SilentlyContinue
    }
    $procs = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -match '-m\s+sim\.run' })
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    if ($procs.Count) { Write-Host "  stopped Otto (python $($procs.ProcessId -join ', '))" }
}
