# Next step

**Phase 1 is done for Qwen3-1.7B** (JOURNAL, 2026-12-04). Zero-shot: 42% accuracy, 37% on traps, 71 s per
bullet. It is the C0 baseline, and fine-tuning is required.

**Budget: $66 of Claude API credits in total, a hard ceiling** (set by the owner, 2026-12-04). Spent so far: $19.59
(Phase 1–2 about $4, Phase 3 $15.25, relabels $0.30). Use the Batch API (50% off), prompt caching and cheaper models for easy sub-tasks to stretch
it. Modal GPU time is billed separately.

1. **Phase 3 is done** (JOURNAL, 2026-12-04): `synth-v1` with cases v3, 1,494 drafting labels (33% traps) and
   540 placements, gate passed. Spent: $19.29 of $66.
   - **Claude is out as teacher and judge for now** (2026-12-05): Anthropic refused the judge batch
     (`reasoning_extraction`) and suspended Opus twice. The 1,494 Sonnet labels stay in the examples table, not
     trained on for now. The owner checked the project is allowed under Claude's terms and asked support
     (access back in an estimated 2–4 weeks). No distill requests to Claude meanwhile; prompts carry the task only.
   - **Training files are built** (2026-12-05, JOURNAL): DeepSeek Flash labeled all 1,494 cases, the DeepSeek
     judge (strict-1b) passed 639 of its 972 drafts, `distill export` wrote
     `/data/distill/data/synth-v1/export`: train 764 (504 with a draft), val 87, test 54, test-unseen 78, plus 338
     negatives for DPO ("no draft" labels whose tries were all rejected are dropped; owner check of 50: 20% bad
     before that rule, JOURNAL 2026-12-06). To rebuild after new owner tags: `distill export 20261205-185706-gen-labels---deepseek-flash---1494`.
     DeepSeek balance after the runs: about $4 (owner's top-ups are their action).
   - The owner's tags: 157 on the variant-review sets (Sonnet, Flash, Pro), the reference to measure any judge
     (`judge TAG_RUN --owner-tagged --spec …`, then compare). The 20 placement-review labels are not tagged;
     placement stays out of the first training run.
   - Done in the export: the 3 cases whose keyword is already in the original are dropped. The 33 relabeled
     Sonnet labels no longer matter (the Flash labels replace them). Later, with placement: turn the 38 placement
     slots the drafter can't fill into gaps (JOURNAL, 2026-12-05).
2. **Phase 4: first adapter trained** (2026-12-06, JOURNAL): `20261206-101428-train-lora---qwen3-1-7b---764`, val
   loss 0.243 (epoch 2), JSON 100%, same draft/none choice 86% on val, $0.23. `distill train` reruns it (L4, cap
   max_usd_gpu = 5). Next: serve it (the slm-bench llama-server with `--lora /models/<adapter>.gguf` on the base
   Q4_K_M; copy adapter.gguf to C:\JobSearch\models), with the export's short system prompt and without the
   achievement guide the production code appends.
3. **Phase 5: benchmark against gpt-5.4-mini** (today's production model: 83% accuracy, 42% on traps, truthful
   0.77 in the bake-off, judged by Opus). Both models are re-scored by the same judge. Options: astra via Codex
   ($0, stricter than the owner: 94% of bad caught, 38% of good flagged; real cases may go to it), or Opus once
   Anthropic restores access (2–4 weeks). Real cases never go to DeepSeek.
   - **Done** (2026-12-06, JOURNAL), judged by astra. The adapter is ahead on the choice (87.5% vs 78.1%), on traps
     (100% vs 32%) and on truth (0.84 vs 0.67), slightly behind on naturalness (3.62 vs 3.80). It is 7× slower
     (19.5 s vs 2.6 s per bullet). All drafts of both models graded.
   - **Public baseline done** (2026-12-06, JOURNAL): `vsr9awc/resume-optimizer` (Qwen2.5-1.5B, Q8_0, `bench --plain`),
     the closest public model to the task. Right choice 37.5% (adapter 87.5%), a draft when one was possible 20%,
     real cases 37.5%; it ignores the keyword and invents numbers. No public model replaces the student. Its 13
     kept drafts are truthful 0.15 (adapter 0.84, gpt-5.4-mini 0.62) by astra. Its GGUF and weights (~4.7 GB) are in
     C:\JobSearch\models\ and can be deleted.
   - **Serving on the GTX 1060** (the owner's unused gaming PC, on the VPN), the fix for latency:
     - Why: generating each token reads the whole model (~1.1 GB at Q4_K_M) from memory. The 1060 has ~192 GB/s;
       the server's CPU reaches ~10 tok/s. Expected on the 1060: ~60–90 tok/s generation, the prompt in under
       0.5 s, so **~2–3 s per bullet**, on par with gpt-5.4-mini, at no running cost.
     - Bonus: 6 GB of VRAM fits Q8_0 or even the bf16 base (3.4 GB), the precision the adapter was trained on.
     - Setup: llama.cpp built for **CUDA 12** (CUDA 13 dropped Pascal), NVIDIA driver from the 580 branch (the last
       one with Pascal support, as far as known). `llama-server.exe` on Windows, or Docker with the GPU, with the
       same model, adapter and flags as `slm-lora`. The app points at `http://<pc-vpn-address>:8080` instead of
       `http://slm-lora:8080`.
     - Availability: the PC must be on, or the app falls back to gpt-5.4-mini (or the CPU server) when it doesn't
       answer.
     - **Wired** (2026-12-07): the drafting chain (`services/drafter.py`): GPU PC → `slm-lora` on the server's CPU →
       gpt-5.4-mini; the PC awake 09:00–22:00 (owner, to save power). Setup: `deploy/gpu-pc/README.md`. To do: set
       the PC up, then bench it (`--short-prompt`) and measure the placement union on it.
     - Not Modal: a serverless GPU has 10–60 s cold starts, and keeping an L4 warm costs ~$540/month.
     - Already tried on the CPU: more threads (no gain; 2 cores) and the prompt cache (on; "no draft" ~2.5 s).
       Left on the CPU: shorter answers, e.g. dropping `swaps` (needs a retrain), maybe 30–50%.
4. **Placement without training** (2026-12-06, JOURNAL): an embedding shortlist holds the labeled achievement 81% of
   the time at top 5 and 88% at top 8 (24-achievement CVs); the drafter then keeps only what is true. The student's own
   PLACE pick takes 78–300 s on the CPU (2 of 3 failed): **paused until the GTX 1060 serves the model**, then measure
   the shortlist plus that pick together, before deciding to train placement.
5. Free, on the server: speed of Qwen3-0.6B (`--speed-only`), to settle C5 (0.6B vs 1.7B).
   Bench small Qwen4 sizes too when they are released (only the 35B-A3B is out, too big for the server).

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
