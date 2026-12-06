# Distillation: drafting CV variants with a small local model

**Picking this up in a new session (Claude Code, Cursor…)?** Read this file, then the end of
[`JOURNAL.md`](JOURNAL.md) (what was tried, what it gave, what was decided), then [`NEXT.md`](NEXT.md) (the next
step). Every run has a folder in `runs/<run_id>/` holding `report.md`, `metrics.json` and `config.json`. The monitor's
**Distill** tab (`#/distill`) shows the same runs live.

**To learn from it:** [`SYNTHETIC_DATA.md`](SYNTHETIC_DATA.md) walks through how the training data was made, step
by step: the goal, the problems met, how they were solved, and the theory behind each step (distillation, hard
negatives, entailment vs similarity, judge calibration, label noise, LoRA), with formulas and examples.
[`TRAINING.md`](TRAINING.md) covers the training itself: labels to chat examples, the format, the answer-only loss,
LoRA, the PyTorch loop and the checks, with pointers to the code.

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
| 2 | Choose the teacher: Haiku / Sonnet / Opus 5.5 and astra (`gpt-6.2-astra` via Codex, $0 on the ChatGPT plan) on the 64 bench cases, judged blind by Opus; gpt-5.4-mini (today's production model) as the baseline | `distill teacher` | ~$5 |
| 3 | Dataset: real postings from public boards (Greenhouse, Lever, Ashby), keywords extracted per posting, personas in ~30 role families written from real requirement lines, cases drawn by embedding similarity bands, labels from the production drafting code with the teacher, placement examples, diversity report and gate. Pilot first | `distill gen` (below) | within the $66 ceiling |
| 4 | Training on Modal: C0–C5 (below) | to build | GPU |
| 5 | Evaluation on every split, regression gate, tagger | monitor `#/distill` | judge |

Before any paid phase, Claude shows the estimate and waits for the owner's go-ahead and caps in
[`budget.toml`](budget.toml). The caps are 0 by default, so nothing paid can run until the owner sets them.
**Ceiling:** `max_usd_claude_total` (66) is every run together, ever: the Claude credits there are for this
project. The ledger refuses any call that would pass it, whatever the run's own cap. The owner authorized Phases
2–3 to run without asking within it (2026-12-04); Phase 4 waits for the owner's Modal account.

### Phase 3: how the dataset is made (`jobtracker/distill/gen.py`)

1. **Postings** (free): `seeds/companies.json` lists live public boards (checked with `lexicon.probe`). Whole boards
   are fetched once (one request per company, cached in `data/boards/`), tagged with a role family from the title
   (`lexicon.FAMILIES`), capped per company and family, then sampled round-robin across companies.
2. **Keywords** (Haiku): per posting, canonical keyword, kind and aliases → `lexicon.json` with each keyword's
   frequency per role family.
3. **Personas** (Opus): per role family, 4 people per call, 8 achievements each, written from real requirement
   lines and the family's vocabulary, with explicit style variety (length, verbs, numbers, acronyms).
4. **Embeddings** (OpenAI `text-embedding-3-small`, 256 dims, ~free): achievements and keywords.
5. **Support screen** (Haiku, batch, ~$0.25): each achievement's 15 nearest canonical keywords (seen in ≥ 2
   postings, ≤ 3 words) marked supported / near miss / unrelated. Embedding similarity alone measures topic, not
   truth: the pilot's similarity bands gave 72% cases with nothing true to draft.
6. **Cases** (free, `cases-v3.json`): near-duplicate achievements dropped (cosine > 0.93); per achievement, bands
   `close` (a supported keyword), `pair` (two supported, or supported + near miss), `near` (a near miss: the hard
   trap), `far` and `other` (easy traps from the own family far away, or another family). About 25% traps.
7. **Labels** (the teacher): `wording.draft_for`, the production code with its checks, fact check and retry, with
   the teacher in place of the app's model. Kept drafts are targets; the drafts it rejected are kept as negatives.
8. **Placement** (the teacher): the PLACE prompt on each persona's achievements with a mix of supported keywords,
   near misses and keywords of a real posting.
9. **Report and gate**: near duplicates, first-word variety, family balance, trap share, coverage of real
   requirement lines, leakage between splits, label yield. `data/<dataset>/report.json` and the run's report.md.

Every stage saves to `data/<dataset>/` and is skipped when done, so `distill gen` resumes after a stop.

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
| `jobtracker/distill/teacher.py` | Phase 2: teachers as `provider:model[:effort]` (Claude, OpenAI, Codex), the bake-off |
| `jobtracker/distill/lexicon.py` | public job boards: probe, fetch, role families, requirement lines |
| `jobtracker/distill/gen.py` | Phase 3: the synthetic dataset pipeline, report and gate |
| `jobtracker/distill/notify.py` | push to the owner's phone when a run ends; `distill watch` |
| `monitor/distill_queries.py`, `monitor/web/monitor.js` | Distill pages: runs, budget bars, live curves (polling every 3 s while a run is running), costs, tagger |
| `distill/budget.toml` | caps and GPU hourly rates (the owner sets them) |
| `distill/seeds/` | generic benchmark cases (drafting, placement) and `companies.json` (live public job boards) |
| `distill/runs/<id>/` | per-run report, metrics, config; `samples.jsonl` is git-ignored |
| `distill/data/`, `distill/adapters/` | datasets and LoRA adapters (git-ignored) |

## Commands

```bash
python -m jobtracker distill status
python -m jobtracker distill estimate --plan pilot
python -m jobtracker distill bench --url http://127.0.0.1:8090 --model Qwen3-1.7B-Q4_K_M [--seed-only] [--judge]
python -m jobtracker distill bench --url … --model NAME --plain   # a public plain-text rewriter, in its own prompt format
python -m jobtracker distill watch [RUN_ID]      # push a notification when the run (default: the running one) ends
python -m jobtracker distill import PATH         # merge another distill.db (e.g. a laptop's) into this one
python -m jobtracker distill tag [--type variant-review|placement-review] [--n N]   # new tag sets (free)
python -m jobtracker distill tag --retire RUN_ID # take a set off the Tag tab (its tags are kept)
```

**Tagging** (monitor, **Tag** tab): sets of the teacher's labels for the owner to check, one kind of task per set.
`variant-review` shows each draft's changes against the original with the app's own word diff
(`web/js/wordiff.js`, served to the monitor as `/shared/wordiff.js`); `placement-review` shows which achievement
each keyword went on. Easy traps with no draft are pre-tagged ok ("auto", `distill pretag`); the tagger's
guidelines (key g) say what ok and bad mean for each type. Task types: `store.TASK_TYPES`.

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
