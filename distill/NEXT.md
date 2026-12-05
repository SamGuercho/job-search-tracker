# Next step

**Phase 1 is done for Qwen3-1.7B** (JOURNAL, 2026-12-04). Zero-shot: 42% accuracy, 37% on traps, 71 s per
bullet. It is the C0 baseline, and fine-tuning is required.

**Budget: $66 of Claude API credits in total, a hard ceiling** (set by the owner, 2026-12-04). Spent so far: $19.59
(Phase 1–2 about $4, Phase 3 $15.25, relabels $0.30). Use the Batch API (50% off), prompt caching and cheaper models for easy sub-tasks to stretch
it. Modal GPU time is billed separately.

1. **Phase 3 is done** (JOURNAL, 2026-12-04): `synth-v1` with cases v3, 1,494 drafting labels (33% traps) and
   540 placements, gate passed. Spent: $19.29 of $66.
   - **The owner tagged** the 80 variant-review labels (2026-12-05): 14 bad (17.5%), 8 of the 37 with a draft.
     Next: `distill judge TAG_RUN` (Opus, batch) scored against those tags; if it agrees well, judge the train split
     (~$3–4) and drop what it fails. The 20 placement-review labels are not tagged yet.
   - Not done yet: the export of examples to the student's short-prompt format (part of Phase 4).
   - At export: drop the 33 relabeled labels (runs `20261205-100956`, `20261205-105002`) unless the owner tagged
     them; drop the cases whose keyword is already in the original in another form (the case filter misses
     forms: `synth-v1:draft:p0132:5:style guides`, `p0064:6:a/b testing`, `p0007:0:onboarding` were tagged), and
     turn the 38 placement slots the drafter can't fill into gaps (JOURNAL, 2026-12-05).
2. **Phase 4: training on Modal.** It waits for the owner's Modal account and token on the server.
3. Free, on the server: speed of Qwen3-0.6B (`--speed-only`), to settle C5 (0.6B vs 1.7B).
   Bench small Qwen4 sizes too when they are released (only the 35B-A3B is out, too big for the server).

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
