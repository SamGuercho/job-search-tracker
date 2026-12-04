# Distillation: drafting CV variants with a small local model

**Picking this up in a new session (Claude Code, Cursor…)?** Read this file, then the end of
[`JOURNAL.md`](JOURNAL.md) (what was tried, what it gave, what was decided), then [`NEXT.md`](NEXT.md) (the next
step). Every run has a folder in `runs/<run_id>/` holding `report.md`, `metrics.json` and `config.json`. The monitor's
**Distill** tab (`#/distill`) shows the same runs live.

## Goal

The app drafts CV variants in three LLM calls, today made by `gpt-5.4-mini`:

1. **Placement**: which job keyword fits which achievement (`bullet_builder.PLACE`).
2. **Drafting**: rewording the achievement around the keyword (`wording.INSTRUCTIONS`), followed by the code checks
   in `wording.draft_for`.
3. **Fact check**: a second reader (`wording.CHECK`). It stays on the API for now.

The goal is an open-weights small model that does steps 1 and 2:

- It runs on the home server's CPU at no cost per call, in at most 30 s per bullet, in the background when a job is
  saved.
- It learns from Claude acting as teacher, with no manual labelling.

## The home server (measured 2026-12-04)

| | |
|---|---|
| Machine | Lenovo ThinkPad T470: i5-7200U (2 cores / 4 threads, AVX2), 32 GB RAM (~13 GB free), Intel HD 620 |
| GPU | **None**: training runs on Modal; the server only serves the model |
| Disk | NVMe SSD, ~400 GB free |
| OS | Windows 11 Pro, Docker Desktop on WSL 2 (4 CPUs, 15.5 GB for containers) |
| Shared with | the job-search app, the monitor, and another app (`grocery`, with Postgres), so benchmark at quiet times |
| Access | SSH `admin@desktop-3bmj078`. Open a shared connection once: `ssh -o ControlMaster=yes -o ControlPersist=8h -S ~/.ssh/cm-desktop admin@desktop-3bmj078`; later commands reuse it with `ssh -S ~/.ssh/cm-desktop admin@desktop-3bmj078 …` |

On 2 cores, speed is limited by memory bandwidth (~20 GB/s), and reading a long prompt is the slowest part. A
fine-tuned student doesn't need the ~1.5k-token production instructions, so its prompt drops to ~250 tokens.

## Phases

| Phase | What | Command / where | Paid |
|---|---|---|---|
| 0 | This skeleton: ledger, distill.db, monitor pages, docs | done | no |
| 1 | Choose the student: speed and zero-shot quality of candidate GGUFs on the server CPU | `distill bench` | judge only (cents) |
| 2 | Choose the teacher: Haiku / Sonnet / Opus 5.5 and astra (`gpt-6.2-astra` via Codex, $0 on the ChatGPT plan) on the real cases | to build | ~$5 |
| 3 | Dataset: lexicon of keywords from real postings (Greenhouse, Lever, Ashby, SmartRecruiters, Comeet), blueprints, personas in ~40 tech roles, cases, labels, negatives, audit. Pilot of 10% first | to build | see `distill estimate` |
| 4 | Training on Modal: C0–C5 (below) | to build | GPU |
| 5 | Evaluation on every split, regression gate, tagger | monitor `#/distill` | judge |

Before any paid phase, Claude shows the estimate and waits for the owner's go-ahead and caps in
[`budget.toml`](budget.toml). The caps are 0 by default, so nothing paid can run until the owner sets them.

## Student and teacher for a generative model

A generated answer is a sequence of next-token predictions, each one a classification over ~150k tokens.

- **Hard labels**, or sequence-level distillation: fine-tune with cross-entropy on Claude's output tokens (SFT). This
  is the equivalent of training a classifier on its labels.
- **Soft labels**, or token-level distillation: the loss is `α·CE + (1−α)·T²·KL(p_teacher ‖ p_student)` at each
  position of the answer.
  - It needs the teacher's full next-token distribution over the **same vocabulary**. The Claude API returns no
    token probabilities.
  - So a "logit teacher" from the student's own family supplies it: Qwen3-32B, LoRA-adapted to Claude's labels.
  - It runs teacher-forced on Claude's answers, and its top-50 log-probabilities per token are saved once.
  - This is why Qwen3 students are preferred when scores are close.
- **What doesn't work**:
  - Inputs with nothing true to say are ordinary SFT targets (an empty list of drafts).
  - Bad outputs (invented claims, clumsy, wrong word) can't be learned through cross-entropy. They become DPO
    preference pairs.

| ID | Configuration |
|---|---|
| C0 | Base student, production prompt, few-shot: the baseline |
| C1 | Hard labels (SFT) with a short prompt |
| C2 | C1 + soft labels from the logit teacher, α ∈ {0.3, 0.7}, T = 1 |
| C3 | C1 → DPO on negatives, including the student's own failed samples judged by Claude |
| C4 | C1 on 25 / 50 / 100% of the data: is more teacher spend worth it? |
| C5 | Both student sizes with the best recipe |

On-policy distillation (GKD) is held back for run 2.

**Storage.** One base GGUF per student size on the server, plus LoRA adapters of 30–100 MB each, loaded by
llama.cpp with `--lora`. Only the champion is merged and quantized.

## Data rules

- **Real test set**: the drafting eval cases (`evals/local/drafting/cases.json`), flagged drafts and kept variants.
  It is never used for training. It is git-ignored because it quotes the owner's CV.
- **No owner-CV text in prompts or synthetic data.** Blueprints describe patterns, not the owner's sentences.
- **Splits**: by persona, plus whole role families held out (an "unseen roles" test).
- **Seed cases** (`seeds/`): generic, written for other professions. They are committed.

## Files

| Path | What |
|---|---|
| `jobtracker/distill/store.py` | distill.db (`config.DISTILL_DB`, next to the telemetry DB): runs, metrics, costs, examples, predictions, annotations |
| `jobtracker/distill/budget.py` | the ledger: `check()` before paid work, `record_*()` after. API calls at list price (batch = ½), GPU-seconds × rate |
| `jobtracker/distill/estimate.py` | step-by-step cost assumptions (`distill estimate --plan pilot\|standard`) |
| `jobtracker/distill/student.py` | llama-server client (JSON-schema output, server timings); `drafting_with()` runs the production drafting code with the student |
| `jobtracker/distill/bench.py` | Phase 1 benchmark |
| `jobtracker/distill/journal.py` | JOURNAL.md entries and `runs/<id>/` |
| `monitor/distill_queries.py`, `monitor/web/monitor.js` | Distill pages: runs, budget bars, live curves (polling every 3 s while a run is running), costs, tagger |
| `distill/budget.toml` | caps and GPU hourly rates (the owner sets them) |
| `distill/seeds/` | generic benchmark cases (drafting, placement) |
| `distill/runs/<id>/` | per-run report, metrics, config; `samples.jsonl` is git-ignored |
| `distill/data/`, `distill/adapters/` | datasets and LoRA adapters (git-ignored) |

## Commands

```bash
python -m jobtracker distill status
python -m jobtracker distill estimate --plan pilot
python -m jobtracker distill bench --url http://127.0.0.1:8090 --model Qwen3-1.7B-Q4_K_M [--seed-only] [--judge]
python -m jobtracker distill watch [RUN_ID]      # push a notification when the run (default: the running one) ends
python -m jobtracker distill import PATH         # merge another distill.db (e.g. a laptop's) into this one
```

**Notifications:** a run ends with a push to the owner's devices (the app's Web Push, `jobtracker/distill/notify.py`),
done or error. A device gets it only once Notifications is switched on in the app; on iPhone that means the app added
to the Home Screen. Set `JOBTRACKER_MONITOR_PUBLIC_URL` (the monitor's Tailscale address) and tapping the notification
opens the run's page in the monitor; without it, tapping opens the app.

`bench` talks to a llama-server. On the home server it runs as a container, reached through an SSH tunnel:

```bash
ssh -S ~/.ssh/cm-desktop -O forward -L 8090:127.0.0.1:8090 admin@desktop-3bmj078
```

The container is started on the server with:

```bash
docker run -d --name slm-bench -p 127.0.0.1:8090:8080 -v C:\JobSearch\models:/models ghcr.io/ggml-org/llama.cpp:server -m /models/<file>.gguf -c 4096 -t 4 --jinja
```
