# The GPU PC: the fast step of the drafting chain

Wording drafts are written by the first drafter that answers (`jobtracker/services/drafter.py`):

1. **This PC** (GTX 1060): the fine-tuned student on the GPU, ~2–3 s a call. Awake 09:00–22:00.
2. **The home server's CPU** (`slm-lora` in `deploy/home-server/compose.yaml`): the same model, ~20 s a call, always on.
3. **The API model** (gpt-5.4-mini) with the production prompt, when neither answers.

A sleeping PC costs the app ~2 s (its health check times out) once a minute at most. The fact check that follows a
draft stays on the API model.

## Once, at the PC

1. **Tailscale**: install, sign in to the same tailnet as the home server, and turn on *Run unattended* (it then
   connects at boot, before anyone logs in). Note the PC's address (`tailscale ip -4`, 100.x.y.z).
2. **SSH**: Settings → System → Optional features → add *OpenSSH Server*; then, in an admin PowerShell:
   `Set-Service sshd -StartupType Automatic; Start-Service sshd`. Add your Mac's public key to
   `C:\ProgramData\ssh\administrators_authorized_keys` (an administrator account reads its key from there).
3. **NVIDIA driver from the 580 branch** (the last one known to support Pascal). `nvidia-smi` should list the GTX 1060.

The rest can be done over SSH.

## Setup (over SSH)

1. Copy the model files from the home server's `C:\JobSearch\models` to the same folder here: the Qwen3-1.7B
   Q4_K_M base and `adapter.gguf`.
2. Copy this folder to the PC and run, as an administrator:
   ```
   powershell -ExecutionPolicy Bypass -File setup.ps1 -Base <base file name>.gguf
   ```
   It installs llama.cpp's CUDA 12 build in `C:\JobSearch\llama.cpp`, opens port 8080 to Tailscale addresses
   only, and registers two tasks that run as SYSTEM, without a login:
   - **JobSearch llama-server** (at boot): `start-llama.ps1` runs `llama-server` on the GPU, 4 requests at once
     (a job's variants arrive together), and restarts it when it exits or after the PC wakes from sleep (the GPU's
     memory is lost in sleep). Log: `C:\JobSearch\llama-server.log`.
   - **JobSearch awake hours** (09:00, waking the PC, and at boot): `keep-awake.ps1` keeps it awake until 22:00.
     After that the 15-minute idle timeout puts it to sleep, unless someone is using it.
3. Check: `curl http://127.0.0.1:8080/health` on the PC answers 200 once the model is loaded.

## On the home server

In `.env`:
```
COMPOSE_PROFILES=student
STUDENT_BASE_GGUF=<base file name>.gguf
JOBTRACKER_STUDENT_URLS=http://100.x.y.z:8080,http://slm-lora:8080
```
then `docker compose up -d`. Use the PC's Tailscale IP: MagicDNS names may not resolve inside the container.
Each drafting run's `drafts.result` event in the monitor says who drafted (`drafter`: `student@100.x.y.z`,
`student@slm-lora` or `api`).

## Checks worth doing once

- Speed from the Mac: `distill bench --url http://100.x.y.z:8080 --model gpu-1060 --short-prompt`.
- The schedule: put the PC to sleep by hand in the evening and see that it is back at 09:00 (wake timers need
  *Allow wake timers*, which setup.ps1 turns on; a few BIOSes also need RTC wake enabled).
- After a wake, `/health` answers 200 within a minute or so (`start-llama.ps1` restarts the server).
