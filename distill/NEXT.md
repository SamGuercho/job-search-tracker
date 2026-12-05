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
     trained on, until Anthropic answers. No distill requests to Claude meanwhile.
   - **DeepSeek is the teacher and the judge** (its API terms allow distillation; $10 prepaid 2026-12-05, about
     $7.4 left before the runs below; the ledger shows peak prices, off-peak and weekends are half):
     - `distill label-all deepseek:deepseek-flash:high` labels all 1,494 cases into a run of its own (started
       2026-12-05; see JOURNAL for its run id and result).
     - Then `distill judge RUN --spec deepseek:deepseek-v4-pro:high --drafts-only` (judge strict-1: 80% of the
       owner's bad labels caught, 25% false alarms). A budget stop resumes by running it again. If the balance
       runs out, the owner tops up (their action), or the unjudged drafts are left out of the export.
   - The owner's tags: 157 on the variant-review sets (Sonnet, Flash, Pro), the reference to measure any judge
     change (`judge TAG_RUN --owner-tagged --spec …`, then compare). The 20 placement-review labels are not tagged.
   - Not done yet: the export of examples to the student's short-prompt format (part of Phase 4). It takes the
     Flash labels: drafts the judge passed, "no draft" labels as they are (subsampled to keep "no draft" under
     45%), the owner's tags overriding the judge where they exist.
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
