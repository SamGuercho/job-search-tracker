# Next step

**Phase 1 is done for Qwen3-1.7B** (JOURNAL, 2026-12-04). Zero-shot: 42% accuracy, 37% on traps, 71 s per
bullet. It is the C0 baseline, and fine-tuning is required.

**Budget: $66 of Claude API credits in total, a hard ceiling** (set by the owner, 2026-12-04). The Phase 2
bake-off uses about $5 of it. Phase 3 must fit what is left: the pilot plan (about $41) fits, the standard plan
(about $193) does not. Use the Batch API (50% off), prompt caching and cheaper models for easy sub-tasks to stretch
it. Modal GPU time is billed separately.

1. **Phase 2: teacher bake-off** (paid, about $5; set `max_usd_claude` in `distill/budget.toml` first).
   - Run Haiku 5.5, Sonnet 5.5 (medium and high effort), Opus 5.5 and `gpt-6.2-astra` (Codex, $0) on the same 64
     cases with the production prompts, scored like the student, plus the judge.
   - This also gives today's production model's score (`gpt-5.4-mini`) as a reference.
   - To build: `distill teacher --models ...`, reusing `bench.quality` with `llm.structured` pointed at each
     teacher.
2. Free, on the server: speed of Qwen3-0.6B (`--speed-only`), to settle C5 (0.6B vs 1.7B).
3. Small fixes:
   - Cold speed calls must send `cache_prompt: false`.
   - Running a bench on the server shouldn't need the real cases copied into `/app` as root: use a configurable
     path under `/data/distill`.

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
