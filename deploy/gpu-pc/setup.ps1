# One-time setup of the GPU PC as the fast step of the drafting chain (README.md in this folder).
# Run in an elevated PowerShell (or over SSH as an administrator), from this folder:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# Safe to run again: it replaces what it installed.
param(
    [string]$Dir = "C:\JobSearch",
    [string]$Base = "Qwen3-1.7B-Q4_K_M.gguf",
    [string]$Adapter = "adapter.gguf",
    [int]$Port = 8080,
    [int]$AwakeFrom = 9,
    [int]$AwakeUntil = 22
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Windows PowerShell 5 downloads many times slower while drawing it

# 1. llama.cpp built for CUDA 12 (CUDA 13 builds dropped Pascal cards like the GTX 1060), plus its CUDA runtime
$llama = Join-Path $Dir "llama.cpp"
if (-not ((Test-Path (Join-Path $llama "llama-server.exe")) -and (Test-Path (Join-Path $llama "cudart64_12.dll")))) {
    New-Item -ItemType Directory -Force -Path $llama | Out-Null
    # The newest build release (tags b<number>) with CUDA 12 files: GitHub's "latest" can be another kind of release
    $cuda12 = "win-cuda-12[.\d]*-x64\.zip$"
    $release = Invoke-RestMethod "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30" |
        Where-Object { $_.tag_name -match "^b\d+$" -and ($_.assets.name -match $cuda12) } | Select-Object -First 1
    if (-not $release) { throw "No recent llama.cpp build with CUDA 12 Windows files" }
    $assets = $release.assets | Where-Object { $_.name -match $cuda12 }
    Write-Host "llama.cpp $($release.tag_name)"
    foreach ($a in $assets) {   # llama-<tag>-bin-win-cuda-12.x-x64.zip and cudart-llama-bin-win-cuda-12.x-x64.zip
        $zip = Join-Path $env:TEMP $a.name
        Write-Host "Downloading $($a.name)"
        Invoke-WebRequest $a.browser_download_url -OutFile $zip
        Expand-Archive $zip -DestinationPath $llama -Force
        Remove-Item $zip
    }
}
foreach ($f in @($Base, $Adapter)) {
    if (-not (Test-Path (Join-Path $Dir "models\$f"))) { Write-Warning "Missing $Dir\models\${f}: copy it from the home server" }
}

# 2. Port open to the VPN only (Tailscale addresses are 100.64.0.0/10)
Get-NetFirewallRule -DisplayName "JobSearch llama-server" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "JobSearch llama-server" -Direction Inbound -Protocol TCP -LocalPort $Port `
    -RemoteAddress "100.64.0.0/10" -Action Allow | Out-Null

# 3. The model server: at boot, as SYSTEM (no login needed), restarted if the script itself dies
$here = $PSScriptRoot
Copy-Item (Join-Path $here "start-llama.ps1"), (Join-Path $here "keep-awake.ps1") $Dir -Force
# (-DontStopIfGoingOnBatteries: else Windows ends the tasks for good when a laptop is unplugged, even for a second)
$ps = "powershell.exe"
$serverAction = New-ScheduledTaskAction -Execute $ps -Argument ("-NoProfile -ExecutionPolicy Bypass -File " +
    "`"$Dir\start-llama.ps1`" -Dir `"$Dir`" -Base `"$Base`" -Adapter `"$Adapter`" -Port $Port")
$serverSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "JobSearch llama-server" -Force -Action $serverAction `
    -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $serverSettings `
    -Principal (New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest) | Out-Null

# 4. Awake hours: woken at 09:00 (and on at boot), kept awake until 22:00, then the idle timeout puts it to sleep
$awakeAction = New-ScheduledTaskAction -Execute $ps -Argument ("-NoProfile -ExecutionPolicy Bypass -File " +
    "`"$Dir\keep-awake.ps1`" -From $AwakeFrom -Until $AwakeUntil")
$awakeSettings = New-ScheduledTaskSettingsSet -WakeToRun -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$triggers = @((New-ScheduledTaskTrigger -Daily -At ("{0:D2}:00" -f $AwakeFrom)), (New-ScheduledTaskTrigger -AtStartup))
Register-ScheduledTask -TaskName "JobSearch awake hours" -Force -Action $awakeAction -Trigger $triggers `
    -Settings $awakeSettings -Principal (New-ScheduledTaskPrincipal -UserId "SYSTEM" -RunLevel Highest) | Out-Null

# 5. Power plan: wake timers allowed (or 09:00 can't wake it), sleep after 15 idle minutes, no hibernation
powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1
powercfg /change standby-timeout-ac 15
powercfg /change hibernate-timeout-ac 0
powercfg /setactive SCHEME_CURRENT

Start-ScheduledTask -TaskName "JobSearch llama-server"
Start-ScheduledTask -TaskName "JobSearch awake hours"
Write-Host "Done. Check: curl http://127.0.0.1:$Port/health  (200 once the model is loaded)"
