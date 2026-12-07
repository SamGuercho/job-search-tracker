# Keeps the PC awake from 09:00 to 22:00 (the "JobSearch awake hours" task starts it at 09:00, waking the PC, and
# at boot). Outside those hours it does nothing: the normal idle timeout (setup.ps1 sets 15 min) puts the PC to
# sleep, so at 22:00 it sleeps about 15 minutes later, unless someone is using it (keyboard, mouse, a game).
# Drafting requests don't count as use: at night the app falls back to the home server.
param([int]$From = 9, [int]$Until = 22)

$now = Get-Date
if ($now.Hour -lt $From -or $now.Hour -ge $Until) { exit 0 }

Add-Type -Namespace Win32 -Name Power -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);
'@
$ES_CONTINUOUS = [uint32]"0x80000000"
$ES_SYSTEM_REQUIRED = [uint32]"0x00000001"
# Held as long as this script runs: overrides the idle timeout, and the 2-minute "unattended" sleep that
# Windows applies after a timer wakes the PC with nobody logged in.
[Win32.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED) | Out-Null

$end = (Get-Date).Date.AddHours($Until)
while ((Get-Date) -lt $end) { Start-Sleep -Seconds 60 }
[Win32.Power]::SetThreadExecutionState($ES_CONTINUOUS) | Out-Null
