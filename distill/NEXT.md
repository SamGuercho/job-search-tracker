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
2. **Phase 4: training on Modal: the script is ready** (`distill train`, 48e9289; not run yet). It waits for the
   owner's Modal token: MODAL_TOKEN_ID and MODAL_TOKEN_SECRET in the server's .env, then the app container
   recreated so it reads them. Then `distill train` (L4, ~$0.30–0.50, cap max_usd_gpu = 5 in /data/distill/budget.toml):
   LoRA r16 on all projections, 3 epochs, lr 2e-4, answer-only loss, the best epoch by val loss, a greedy pass on
   val (JSON ok, same draft/none choice), and adapter.gguf in /data/distill/adapters/<run id>. The prompt matches
   llama-server's rendering (checked: Qwen3 template, empty think block). Serving: the slm-bench container with
   `--lora /models/<adapter>.gguf` on the base Q4_K_M; the student path must use the export's short system prompt
   and skip the achievement guide the production code appends.
3. **Phase 5: benchmark against gpt-5.4-mini** (today's production model: 83% accuracy, 42% on traps, truthful
   0.77 in the bake-off, judged by Opus). Both models are re-scored by the same judge. Options: astra via Codex
   ($0, stricter than the owner: 94% of bad caught, 38% of good flagged; real cases may go to it), or Opus once
   Anthropic restores access (2–4 weeks). Real cases never go to DeepSeek.
4. Free, on the server: speed of Qwen3-0.6B (`--speed-only`), to settle C5 (0.6B vs 1.7B).
   Bench small Qwen4 sizes too when they are released (only the 35B-A3B is out, too big for the server).

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
