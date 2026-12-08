# Runs the drafting model on the GPU and keeps it running (started at boot by the "JobSearch llama-server" task).
# Restarts llama-server when it exits, and after the PC wakes from sleep (the GPU's memory is lost in sleep): a
# wake shows up as a jump in the clock between two checks.
param(
    [string]$Dir = "C:\JobSearch",
    [string]$Base = "Qwen3-1.7B-Q4_K_M.gguf",
    [string]$Adapter = "adapter.gguf",
    [int]$Port = 8080,
    [int]$Slots = 4        # requests served at once (a job's variants arrive together); 4096 tokens of context each
)
$exe = Join-Path $Dir "llama.cpp\llama-server.exe"
$models = Join-Path $Dir "models"
$log = Join-Path $Dir "llama-server.log"
$llamaArgs = @("-m", (Join-Path $models $Base), "--lora", (Join-Path $models $Adapter),
          "-ngl", "99", "-c", "$(4096 * $Slots)", "-np", "$Slots", "--jinja", "--host", "0.0.0.0", "--port", "$Port")

while ($true) {
    Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
    $p = Start-Process -FilePath $exe -ArgumentList $llamaArgs -NoNewWindow -PassThru `
        -RedirectStandardError $log -RedirectStandardOutput "$log.out"
    $last = Get-Date
    while (-not $p.HasExited) {
        Start-Sleep -Seconds 30
        $now = Get-Date
        if (($now - $last).TotalSeconds -gt 120) {   # the PC slept: start fresh
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
            break
        }
        $last = $now
    }
    Start-Sleep -Seconds 5
}
