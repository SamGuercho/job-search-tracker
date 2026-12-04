# Next step

**Phase 1 is done for Qwen3-1.7B** (JOURNAL, 2026-12-04). Zero-shot: 42% accuracy, 37% on traps, 71 s per
bullet. It is the C0 baseline, and fine-tuning is required.

**Budget: $66 of Claude API credits in total, a hard ceiling** (set by the owner, 2026-12-04). The Phase 2
bake-off uses about $5 of it. Phase 3 must fit what is left: the pilot plan (about $41) fits, the standard plan
(about $193) does not. Use the Batch API (50% off), prompt caching and cheaper models for easy sub-tasks to stretch
it. Modal GPU time is billed separately.

1. **Phase 3: dataset** (`distill gen`, running on the server since 2026-12-04). **Don't push while it runs:** a
   push updates the server, which restarts the app container and stops the run (it resumes with `run_gen.sh`).
   - It runs `/data/distill/run_gen.sh`: **the pilot only** (300 drafting cases, cap $8). The owner wants to see the
     pilot converge before spending more: the full run (`distill gen --cap N`) waits for their go-ahead.
   - Logs: `/data/distill/gen-pilot.log`, `gen-full.log`. Report: `data/synth-v1/report.json` and the run's
     report.md.
   - Check the report, then read 50 random examples and write a teacher-quality note in the journal.
   - If the gate failed, look at which check failed, fix the generator and run `distill gen` again (it resumes).
2. **Phase 4: training on Modal.** It waits for the owner's Modal account and token on the server.
3. Free, on the server: speed of Qwen3-0.6B (`--speed-only`), to settle C5 (0.6B vs 1.7B).

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
