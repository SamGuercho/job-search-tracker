# Distillation journal

Append-only: one entry per run, newest last. `jobtracker/distill/journal.py` writes the entries; the decisions and
next steps are filled in by hand once the results have been read. Details live in `runs/<run_id>/report.md`.

## 2026-12-04 · Phase 0: skeleton and plan
- **Run:** none (no spend)
- **What:**
  - Measured the home server over SSH: ThinkPad T470, i5-7200U with 2 cores, 32 GB RAM, **no GPU**.
  - Built the distill package (ledger, distill.db, cost estimate, student client, Phase 1 benchmark), the monitor's
    Distill tab and tagger, and generic seed cases (40 drafting cases, 6 placement CVs across ~25 tech roles).
- **Results:** `distill estimate`: pilot ≈ $57 (API $41 + GPU $16, ~4 GPU hours); standard ≈ $239 (API $177 + GPU
  $62, ~16 GPU hours).
- **Cost:** $0.00
- **Decision:**
  - Train on Modal; serve on the server's CPU with llama.cpp.
  - Background drafting when a job is saved, at most 30 s per bullet, so students up to ~4B qualify.
  - Teacher: Claude, with `gpt-6.2-astra` via Codex added to the Phase 2 bake-off because it costs $0 on the ChatGPT
    plan.
  - Ground the keywords in real postings from public job boards.
- **Next:** Phase 1. Download the candidate GGUFs to the server and run `distill bench` on each (see NEXT.md).

## 2026-12-04 · Student benchmark: Qwen3-1.7B-Q4_K_M
- **Run:** `20261204-132443-bench-qwen3-1-7b-q4-k-m` (config `7736bf79044d`, data `bench-v1`) · report: `distill/runs/20261204-132443-bench-qwen3-1-7b-q4-k-m/report.md`
- **What:** Phase 1 zero-shot benchmark on the home server CPU.
- **Results:** speed only, with 4 threads and the app plus the grocery app running.
  - Prompt reading: **~37 tok/s**, below the 60–100 estimated.
  - Generation: **6.7 tok/s** after the long prompt, **11.1 tok/s** after the short one.
  - Production prompt (1,344 tokens in, ~330 out): **80 s** cold, 60 s warm, per call.
  - Short prompt (135 tokens in, ~145 out): **15 s** per call.
- **Cost:** $0.00
- **Decision:**
  - Time per call ≈ prompt tokens / 37 + output tokens / ~9.
  - Zero-shot with the production prompt is far over the 30 s per bullet, so fine-tuning is required for speed as
    well as quality.
  - The student's output must be short: drop `swaps`, keep `evidence` short, one or two drafts, ~80 tokens, which
    gives ~15 s per bullet at 1.7B.
  - A 4B model would be ~2.3× slower (~35 s or more): **out** at this target. Candidates are now **0.6B–1.7B**, and
    C5 becomes 0.6B vs 1.7B.
- **Next:**
  - Zero-shot quality of Qwen3-1.7B: about 1.5 h of server CPU at the production prompt's speed, to be run somewhere
    else or at night.
  - Speed of Qwen3-0.6B and Gemma-3-1B.
  - Compare `-t 2` with `-t 4`.

## 2026-12-04 · Zero-shot quality: Qwen3-1.7B-Q4_K_M (on the server)
- **Run:** `20261204-115751-bench-qwen3-1-7b-q4-k-m` (data `bench-v1`) · report: `distill/runs/20261204-115751-bench-qwen3-1-7b-q4-k-m/report.md`
- **What:** the first full Phase 1 run made entirely on the server: the app container calls the `slm-bench` llama.cpp
  container. It covered 64 drafting cases (24 real, 40 seed from other professions) and 6 placement CVs, with the
  production prompts, the fact check off and no judge. It took 83 min.
- **Results:**
  - **Drafting accuracy:**

    | Cases | Accuracy | Found when expected | Empty on traps |
    |---|---|---|---|
    | All | **42%** | 44% | 37% |
    | Real | 29% | 31% | 25% |
    | Seed | 50% | 52% | 46% |

    The model misses half the keywords that fit, and drafts on most traps.
  - **Schema errors:** 0. Constrained JSON output works.
  - **Latency:** **71 s** per bullet at p50 and **112 s** at p95. The 30 s target is far off.
  - **Placement:** slot accuracy **94%**, but **gap accuracy 0%**: it never says a keyword fits no achievement. It
    takes 27 s per CV.
  - **Measurement bug:** the speed table shows prompt_tokens = 1, so the "cold" calls hit llama.cpp's prompt cache
    (left warm by the false starts). Use the 13:24 speed run for speed. Fix: send `cache_prompt: false` for the
    cold call.
- **Cost:** $0.00
- **Decision:**
  - Zero-shot 1.7B is unusable for drafting, as expected. It is the **C0 baseline** to beat.
  - Fine-tuning is needed for quality and for speed, through a short prompt and short output.
  - The real cases are harder than the seed ones (29% against 50%): keep both in every evaluation.
  - Placement is the easier task. The student mainly has to learn to leave a keyword unplaced.
  - Notifications: runs now push to the owner's phone when they end (`distill/notify.py`).
- **Next:**
  - Phase 2, the teacher bake-off. It is paid (about $5) and needs caps in `budget.toml`.
  - Speed of Qwen3-0.6B: free, about 10 min of server time.
