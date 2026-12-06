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

## 2026-12-04 · Teacher bake-off (Phase 2)
- **Runs:** `20261204-133957-teacher-*` (one per teacher; data `bench-v1`) · table: `runs/20261204-133957-teacher-bakeoff/report.md` (on the server)
- **What:** the same 64 cases (24 real, 40 seed) and 6 placement CVs as the student benchmark, through the
  production drafting code (fact check off). Opus 5.5 judged the drafts blind. gpt-5.4-mini is today's
  production model: the **baseline**, not a candidate.
- **Results:**

  | Model | Accuracy | Real | Found | Traps | Natural (1–5) | Truthful | Placement slots | p50 s | $/case |
  |---|---|---|---|---|---|---|---|---|---|
  | gpt-5.4-mini (baseline) | 83% | 75% | 100% | **42%** | 3.75 | 0.77 | 100% | 2.4 | ~0.001 |
  | Haiku 5.5 medium | 97% | 100% | 96% | 100% | 4.28 | 0.95 | 100% | 4.3 | ~0.0003 |
  | Sonnet 5.5 medium | 100% | 100% | 100% | 100% | 4.17 | 0.96 | 100% | 2.5 | ~0.004 |
  | Opus 5.5 medium | 98% | 100% | 98% | 100% | 4.40 | 0.99 | 100% | 3.7 | ~0.008 |
  | **Sonnet 5.5 high** | 98% | 100% | 98% | 100% | **4.42** | **1.00** | 100% | 3.1 | ~0.004 |
  | astra high (Codex) | 70% | 100% | 58% | 100% | 4.65 | 1.00 | 0% | 13.6 | $0 |

  - The "Teacher $" column of the run tables only covers the last case: `bench.quality` clears the call log for
    every case. Now fixed to read the ledger. The per-case prices above come from it.
  - 64 cases is a small sample: gaps under about 10 points may be noise.
- **Cost:** about $5 in total, mostly the Opus judging.
- **Decision:**
  - **Sonnet 5.5 high writes the labels and placements:** Opus quality at half the price.
  - **Haiku 5.5 extracts keywords.**
  - **Opus 5.5 writes the personas,** which is few calls and where quality and variety matter most.
  - astra is not used:
    - It writes the most natural drafts but finds a draft for only 58% of the keywords that fit.
    - It failed placement entirely (probably the Codex strict schema).
    - It takes 14 s per call.
  - The baseline's 42% on traps confirms the bad experience in the app: it inserts keywords that aren't true.
- **Next:** Phase 3. The dataset pipeline (`distill gen`) runs on the server: a 300-case pilot, then the full run
  if the diversity gate passes.

## 2026-12-04 · Dataset pilot (Phase 3) and a sampling check
- **Runs:** `20261204-173743-gen-synth-v1-pilot` ($6.96) · `20261204-183240-gen-synth-v1-v2-sampling-check--60-labels` ($0.63)
- **Pilot made:** 912 postings from 142 companies, 9,541 keywords (Haiku), 133 personas with 1,064
  achievements in 31 families (Opus), 1,576 cases, 300 drafting and 266 placement labels (Sonnet high, sync).
  Cost per model: Sonnet $4.88 (566 labels, $0.0086 each), Opus $1.44, Haiku $0.63, embeddings $0.001.
- **Gate:** diversity passed (near duplicates 0.09%, top first word 4.2%, largest family 4.3%, no leakage, yield
  100%). **Trap share failed: 72% of the cases had nothing true to draft** (target 15–45%). 96.6% of placements
  leave a gap.
- **Why:** the labels are right; the cases are wrong. Cases were drawn by embedding similarity between keyword and
  achievement. No draft by similarity: under 0.4 → 95–100%, 0.4–0.5 → 63–76%, 0.5–0.55 → 44%, over 0.55 → 8%. Most
  pilot cases sat under 0.5, many with one-off keyword phrases.
- **Sampling v2** (`cases-v2.json`): only canonical keywords (seen in ≥ 2 postings, ≤ 3 words), nearest keywords
  from the whole lexicon, "close" = similarity ≥ 0.52. Checked on 60 labels: **still 73% none, close 19/31.**
  Reading them: similarity measures topic, not truth ("Factory Acceptance Testing" near "wrote the test plan for
  the HL7 upgrade"). Most refused close cases got no candidate at all; the rest were "not true here" (an overstated
  verb) or the keyword "bolted on". The teacher is strict and right.
- **Decision:** no similarity threshold fixes this. Proposed: a cheap **support screen** (Haiku, about $0.35 in
  batch): for each achievement, its ~15 nearest canonical keywords are marked supported / near miss / unrelated.
  Close cases come from "supported", hard traps from "near miss" (the most useful traps: related but not true),
  easy traps from far and other families. Then label the rest in batch (about $6.50). Waits for the owner's go-ahead.
- **Next:** owner's decision on the support screen and the full run (about $7, total spend about $19 of $66).

## 2026-12-04 · Support screen and cases v3
- **Runs:** `20261204-184541-gen-synth-v1-v3-screen-and-check--60-labels` ($1.25) · then
  `20261204-185544-gen-synth-v1-pilot` (batch, 760 labels in all, cap $7.50)
- **Screen** (Haiku low, batch, $0.23): each achievement's 15 nearest canonical keywords marked. 3,261 supported,
  7,454 near miss, 5,245 unrelated. Cases v3 (`cases-v3.json`): 1,494, bands close 844, pair 255, near 231, far 99,
  other 65. Placement v2 mixes supported keywords, near misses and a real posting's keywords.
- **Check, 60 labels (Sonnet high, sync): 25% none** (was 73%): close 3/34, pair 1/13, near 6/7, far 4/5,
  other 1/1. Edits: 25 swaps, 20 restructures. Drafts read well; a few keywords are still wedged in as a modifier
  ("surveillance compliance audit"), and the teacher's own rejections catch most of those.
- **Cost surprise:** a case that gets drafts also gets a fact check and often a retry: $0.017 per label sync,
  about $0.0085 in batch (twice the pilot's average, which was mostly traps). All 1,494 cases would cost about
  $12 more, placements about $1.30.
- **Decision:** label 760 cases (700 more) and the placements in batch, about $7, the amount the owner approved.
  The rest of the cases (~730, about $6) waits for the owner, after a look at this run's report.

## 2026-12-04 · First v3 batch: 760 labels, gate passed
- **Run:** `20261204-185544-gen-synth-v1-pilot` (batch) · **$3.56**, half the estimate: batch price plus the cached
  instructions. 692 new labels (458 draft, 234 none) in 5 rounds (draft → fact check → retry → fact check), 274
  placements, 0 dropped. 4 personas whose Opus call was cut off in the pilot were made again (32 achievements).
- **Gate passed:** none share 0.33, near duplicates, first-word share 4.2%, largest family 4.1%, no leakage, yield
  100%. Edits: 324 swaps, 187 restructures. 580 distinct keywords (skills 227, methods 179, domains 88, tools 51).
  Splits: train 597, val 73, test 38, unseen roles 52. Coverage of real requirement lines: mean nearest 0.51; the
  worst lines are boilerplate (salary ranges, slogans, degree lines).
- **Teacher-quality note (40 random drafting labels, 3 placements read):** about 36/40 clearly right: natural, true,
  minimal changes ("Joined the on-call support rotation", "post-incident review" for a postmortem). Traps all
  correctly empty. Debatable: "balance sheet reconciliation" for a bank reconciliation (slight overclaim), a few
  stiff restructures ("Handled exam room inventory management by restocking…"). Placement places 74% of keywords
  (v2 lists include near misses on purpose); one wrong placement ("code examples" on a hiring bullet).
- **Decision:** the remaining 734 cases are worth labelling at this price (~$3.60), inside the ~$7 the owner
  approved: run `gen-full-2.log`, cap $4.50. Phase 5 should still have the student evaluated on the real cases,
  not only on these labels, since the teacher's few overclaims are learnable too.

## 2026-12-04 · Dataset synth-v1 complete
- **Run:** `20261204-194046-gen-synth-v1-full` (batch) · **$2.85** for the last 734 labels (486 draft, 248 none).
  Phase 3 in all: $15.25 (pilot $6.96, checks $1.88, v3 batches $6.41). Distill total: $19.29 of $66.
- **Dataset (cases v3):** 1,494 drafting labels, label yield 100%, none share 0.33, 997 with drafts (648 swaps,
  349 restructures), 898 distinct keywords; splits train 1,156 / val 141 / test 82 / unseen roles 115. Placement:
  274 v2 + 266 v1 examples. Gate passed on every check. About 770 rejected drafts kept as negatives.
- **Next:** the owner tags 100 labels in the monitor (`distill tag`: 80 drafting mixed by band, 20 placement) to
  measure the bad-label share. Over about 10% → a blind judge pass (Opus, batch, ~$3–4) filters the train split.
  Then Phase 4 on Modal.

## 2026-12-05 · Repeat check and fact check, 33 labels relabeled twice
- **Found while tagging:** "clinical data analysis" next to "Flatiron data" got no draft: every try failed the
  repeat check on "data". 33 of 497 "no draft" labels had a try rejected only for repeating a non-head word of the
  keyword (26 close, 4 pair, 3 near). Placement vs drafting, measured the same day: 38 of 268 placement slots with a
  drafting label for the same pair get no draft (14%); to be turned into gaps at export.
- **Fix 1 (faa4717):** only the keyword's head word is a hard reject; other repeats go to the fact check.
  Relabel `20261205-100956` ($0.09): 23 of 33 got drafts, but about 9 were bad (hedge verbs "supporting X",
  bolted-on keywords, unstated facts). The old check was blunt but blocked real clumsiness.
- **Fix 2 (72577f5):** the fact check gets a NOTE naming the repeated word, and rejects hedge verbs and unstated
  results, methods or sources. Composing keeps any repeat as a hard reject (no fact check there). Relabel
  `20261205-105002` ($0.21): 16 drafts, 17 none. About 9 good, 5–6 still doubtful; two good ones were lost
  ("clinical data analysis", "REST APIs" went back to none).
- **Lesson:** on these borderline cases the fact check is noisy from run to run; prompt tweaks move the balance a
  little, not the noise. Stopped iterating. The current state errs towards "no draft", as the tagging rule wants.
- **Decision:** at export, drop these 33 labels from training unless the owner tagged them (2% of the data); the
  owner's tags and notes are the reference for this kind of case.

## 2026-12-05 · Category knowledge of Qwen3-1.7B; Qwen4
- **Question (owner, while tagging a Looker case):** does a 1.7B model know that Looker is a BI tool, or will it
  miss category keywords for lack of general knowledge?
- **Probe (free, server CPU, base Qwen3-1.7B Q4_K_M, no thinking):** 72 yes/no/unsure questions "Is <tool> <a
  category>?": 24 common pairs 24/24, 24 long-tail pairs 23/24 (missed: Lever as an ATS, an ambiguous word),
  24 wrong pairs 23/24 refused (accepted: Airflow as a BI tool). 2.1 s per question. It never answered "unsure".
- **Reading:** the facts are there for tools that job posts name often; the risk is a confident wrong yes on a
  neighbouring category (orchestration vs BI), not ignorance. A direct question is easier than using the fact
  inside a draft, so Phase 5 adds a category slice to the student's eval. A tool → category hint in the prompt
  is not needed for now.
- **Qwen4 (checked 2026-12-05):** only Qwen4-35B-A3B is out with official GGUFs (Dec 4); about 22 GB at Q4, more
  than the server's free RAM (13.7 of 32 GB, i5-7200U), and heavier to fine-tune. Smaller Qwen4 sizes are
  announced without dates: bench them when they appear (C5).

## 2026-12-05 · Owner tags, the Claude judge refused, DeepSeek as teacher and judge
- **Owner tags (80 Sonnet labels):** 14 bad (17.5%), all in the close and pair bands; 8 of the 37 labels with a
  draft. After review: 10 tags changed (3 "should have found one" flipped to ok when the suggested draft didn't use
  the keyword, 2 clumsy added, missing reasons filled in).
- **Opus judge refused:** the first batch failed with "model suspended for this organization" (temporary); the next
  one was refused by Anthropic with stop category `reasoning_extraction` ("restrictions on reverse engineering or
  duplicating model outputs"), and Opus was suspended again until 16:09 UTC. The prompt then said plainly what the
  project is (personal, non-commercial, one narrow task, a 1.7B model); not tested, as Opus was suspended. The
  question of training on Claude's labels stays open with Anthropic; the 1,494 Sonnet labels are kept but not used.
  Code: a refused batch request is never retried (batch.py), the API's error message is kept.
- **DeepSeek:** its API terms (in effect 2026-04-29, §4.2(3)) allow using outputs for "training other models (such
  as model distillation)". Added as a teacher (`deepseek:MODEL:EFFORT`, JSON mode with the schema in the prompt,
  validated, one retry) and `distill trial SPEC TAG_RUN`: another teacher labels the cases of a tagged set; identical
  labels keep the owner's tag. Only synthetic cases are sent; the real eval cases stay on the server.
- **Same 80 cases, owner-tagged:**

  | | Sonnet 5.5 high | DeepSeek Flash high | DeepSeek V4 Pro high |
  |---|---|---|---|
  | Bad | 14 (17.5%) | 19 (24%) | 17 (21%) |
  | Bad among labels with a draft | 8 / 37 | 16 / 42 | 15 / 43 |
  | Not true / clumsy / should be empty | 4 / 2 / 1 | 9 / 3 / 4 | 2 / 7 / 6 |
  | Cost of the 80 (real, off-peak) | — | ~$0.12 | ~$0.72 |

  Flash inflates roles ("Owned", "Drove", "Secured strategic partnerships"); Pro rarely invents but is clumsier
  ("CUDA high-performance computing kernel", "Joined on-call support"). The hard cases are the same for all three
  (audits → data quality testing, a scorecard → metrics analysis, owning a roadmap → roadmap development).
- **Judge v1 (DeepSeek V4 Pro, the tagger's rules), on the 157 owner tags of the three sets:** agrees 75%, catches
  24 of 50 bad labels (48%), flags 14 of 107 ok ones (13%); only 5 of 17 on Pro's own labels. Too lenient to filter.
- **Correction:** the Qwen4-35B-A3B release noted earlier today is not confirmed by later searches (sources
  conflict); treat it as unverified.
- **Judge strict-1 (8b03c9b):** strict on drafts (each draft is checked: true, natural, minimal, uses the keyword,
  doubt; any failing check or doubt fails the label, the verdict follows the checks), lenient on "no draft" (bad
  only with a fair draft written). Same 157 owner tags: catches 40 of 50 bad labels (80%), flags 27 of 107 ok ones
  (25%). By set: Sonnet 8/14 caught, 8/60 false alarms; Flash 17/19 and 10/25; Pro 15/17 and 9/22. Missed: 3
  "should have found one", 4 clumsy, 2 not true, 1 should be empty. About $0.68 real for the 157. Meets the target
  set before measuring (catch at least 3 in 4 bad labels, flag at most a third of the good ones).
- **Decision: DeepSeek Flash as the teacher, the strict judge as the filter, on the labels with a draft.**
  Reasons: after the filter, Flash's kept drafts are ~2 bad in 28 on the tagged set (Pro's similar), and Flash
  costs a sixth of Pro: relabeling all 1,494 with Pro (~$13 real) plus judging would need a top-up, Flash
  (~$2.3) plus the judge on its drafts (~$4–5) fits the ~$7.4 left. "No draft" labels are not judged: the strict
  judge is lenient there by design and caught 0 of 3 "should have found one" on Flash. Code (66c13bd):
  `distill label-all SPEC` labels every case into a run of its own (the Sonnet labels in the examples table stay
  untouched; resumable), `judge RUN --drafts-only` (labels already judged by the same judge are skipped, so a
  budget stop resumes).
- **What this costs in data:** about a third of Flash's drafts are dropped (bad ones and false alarms), so ~1,000
  examples remain, more of them "no draft" than the 45% gate allows: the export rebalances (subsample "no draft").

## 2026-12-05 · Flash labels, the judge filter, the training files
- **Prompts carry the task only** (owner, 2026-12-05): the context paragraph is out of the judge prompt (judge
  strict-1b, same rules).
- **Flash labels** `20261205-185706-gen-labels---deepseek-flash---1494`: all 1,494 cases, 972 with a draft.
  $5.68 at peak prices (~$2.84 real, weekend off-peak).
- **Judge strict-1b (DeepSeek V4 Pro) on the 972 drafts** (`20261205-191923…`, stopped at its $8 cap, then
  `20261205-195903…`): 639 ok, 333 bad (34%). Reasons: not true 253, clumsy 162, too different 32, should be
  empty 31, missed word 14. $10.79 at peak (~$5.40 real). The owner topped DeepSeek up by $5.
- **Astra as a judge, first look** (Codex, $0): on 62 owner-tagged Sonnet labels it caught 10 of 11 bad and flagged
  9 of 51 ok (18%), then hit the ChatGPT plan's usage limit; the other 95 tags are judged after the reset.
- **Export (`distill export LABEL_RUN`):** chat JSONL, system = a short task-only prompt (~160 words), user = the
  production drafting prompt, assistant = the drafting schema's JSON. Drafts the judge passed; "no draft" labels
  as they are; the owner's tag on an identical label overrides the judge (4 drafts and 29 "no draft" this time);
  the 3 listed cases dropped; "no draft" capped at 45% per split.

  | Split | Examples | With a draft | "No draft" share |
  |---|---|---|---|
  | train | 899 | 509 | 43% |
  | val | 92 | 51 | 45% |
  | test | 58 | 32 | 45% |
  | test-unseen | 80 | 44 | 45% |

  Plus 333 negatives (judge-failed drafts with reasons) for DPO later. Files in `/data/distill/data/synth-v1/export`.
- **Note for serving:** the student must get the same short system prompt; the production code appends the
  achievement guide to the instructions, so the student path has to skip it.
- **Astra as a judge, all 157 owner tags** (runs `20261205-192116…`, `20261206-003005…`, `-003111…`, `-003459…`,
  `-054030…`; the ChatGPT plan's limit stopped it twice, about 60–90 calls per 5-hour window):

  | | Astra (Codex) | DeepSeek V4 Pro, strict-1 |
  |---|---|---|
  | Bad labels caught | 47 / 50 (94%) | 40 / 50 (80%) |
  | Good labels flagged | 41 / 107 (38%) | 27 / 107 (25%) |
  | Sonnet / Flash / Pro: caught | 12/14 · 18/19 · 17/17 | 8/14 · 17/19 · 15/17 |
  | Sonnet / Flash / Pro: flagged | 12/60 · 14/25 · 15/22 | 8/60 · 10/25 · 9/22 |

  Astra is the stricter reader: it misses almost no bad label but fails four in ten good ones, mostly drafts from
  the DeepSeek teachers. As the training filter that would cost too much good data; as the benchmark judge it
  is usable for a comparison (both models get the same strict reader), not for absolute scores.

## 2026-12-06 · Owner check of the training data; "no draft" filter
- **Owner tagged 50 random training examples** (`20261206-085644-gen-training-data-check---50`): 10 bad (20%).
  Drafts: 5 of 29 bad (17%) although the judge passed them: 2 bigger claims ("drove product adoption" from a used
  feature, "toil reduction" from a fairer rotation), 2 clumsy, 1 should be empty. "No draft": 5 of 21 bad, each
  a lost good draft (the owner wrote it in the note).
- **Pattern, on all owner tags (157 + 50):** a "no draft" label where the teacher wrote nothing was never wrong
  (0 of 31); one where it wrote tries and its checks rejected them all was wrong 14 of 26 times (grounding
  and clumsiness checks mostly). Training on those would teach the student to give up too often.
- **Export rule (64b1f56):** such labels are dropped unless the owner tagged them; 163 dropped. Rebuilt:

  | Split | Examples | With a draft | "No draft" share |
  |---|---|---|---|
  | train | 764 | 504 | 34% |
  | val | 87 | 51 | 41% |
  | test | 54 | 32 | 41% |
  | test-unseen | 78 | 44 | 44% |

- **Left as is:** about 1 bad draft in 6 among those the judge passes; the benchmark will say if that is good
  enough. 338 negatives kept for DPO.

## 2026-12-06 · First LoRA (Phase 4) and the efficiency report
- **Run** `20261206-101428-train-lora---qwen3-1-7b---764` (Modal L4, 18.5 min, $0.23): LoRA r16 on Qwen3-1.7B,
  764 train / 87 val, answer-only loss. Val loss 1.557 before training, 0.269 / **0.243** / 0.246 after epochs
  1–3: epoch 2 kept (epoch 3 starts to overfit). Adapter: `adapter.gguf`, 35 MB, in
  `/data/distill/adapters/<run id>`.
- **Greedy answers on the 87 val prompts** (no JSON grammar, which llama-server adds at serving): JSON valid 100%;
  same choice as the label (a draft or none) 86%. Of 51 labels with a draft, the model drafted 42 and gave up on
  9; of 36 "no draft" labels it drafted 3. It errs on the cautious side. Quality of its drafts is not measured
  yet: that is the benchmark (Phase 5).
- **Efficiency (`distill efficiency`):** $30.53 real so far. In the training data 35%, exploration that informed a
  decision 14%, tested but unusable 11% (the Claude teacher comparison), made then redone 38% (pilot labels on
  bad cases $4.88; Sonnet labels and placements $6.37, replaced by DeepSeek; relabels $0.30), paid with nothing
  saved 2% (the first Pro trial's budget stop, the refused Opus batches). Of 1,494 Flash labels, 983 kept (66%).

## 2026-12-06 · Phase 5: the first adapter against gpt-5.4-mini; serving speed
- **Runs:** student `20261206-104241-bench-qwen3-1-7b-lora-20261206` (short system prompt, `--short-prompt`),
  gpt-5.4-mini `20261206-104242-teacher-gpt-5-4-mini`. Drafts graded by astra (`distill grade`).
- **Results:** 64 bench cases, same code checks for both.

  | | Qwen3-1.7B + LoRA | gpt-5.4-mini |
  |---|---|---|
  | Right draft/none choice | **87.5%** | 78.1% |
  | Draft when one was possible | 82% | **98%** |
  | Empty on traps | **100%** | 32% |
  | Real cases (24): right choice | **92%** | 71% |
  | Truthful (astra) | **0.84** | 0.67 |
  | Natural, 1–5 (astra) | 3.62 | **3.80** |
  | Time per bullet, median | 19.5 s | **2.6 s** |

  All drafts graded: the student's 37 and gpt-5.4-mini's 57 (the last 21 after a ChatGPT quota reset).
  - The student is the more careful one: no draft on any trap, more truthful drafts, slightly less natural ones; it
    misses about 1 in 6 possible drafts.
  - Placement is not trained; the student's placement scores (slots 78%, gaps 0%) don't count.
- **Speed on the server** (i5-7200U, 2 cores / 4 threads; 8 val prompts):
  - Threads: `-t 2` is no faster than `-t 4` (median 10.4 s vs 10.7 s, cold prompt). 4 threads kept; there are no
    more to give.
  - Prompt cache: the ~300-token prompt reads at ~35 tok/s (~8.5 s). With `cache_prompt` (the app's default) the
    shared system prompt is reused: a "no draft" answer drops from ~9 s to ~2.5 s.
  - What is left is generation at ~10 tok/s: a 2-draft answer (150–200 tokens) takes ~20 s. Memory bandwidth limits
    it, not threads.
- **Decision:** the adapter beats gpt-5.4-mini on safety; latency is the gap. On the CPU only shorter answers help
  (e.g. no `swaps`, needing a retrain). The real fix is a GPU: see NEXT.md, "Serving on the GTX 1060".
- **Next:** finish grading gpt-5.4-mini's drafts; try serving on the GTX 1060.

## 2026-12-06 · A public resume rewriter on the same bench
- **Question (owner):** is there a public model that already does this task? Searched Hugging Face: a few community
  rewriters, none for placement. The closest for drafting: `vsr9awc/resume-optimizer` (Qwen2.5-1.5B-Instruct, LoRA
  merged, Apache-2.0, 14 downloads). It was trained on ~97k bullet + job description pairs, with rewrites written by
  Qwen2.5-3B, and scored only by text overlap (ROUGE/BLEU/BERTScore).
- **Setup:** downloaded to the server and converted to GGUF **Q8_0** (1.6 GB) with llama.cpp b12973 in a throwaway
  container (pulling images over SSH fails on the Windows credential store, so the app image did the work).
  `distill bench --plain` (new: `student.PlainRewriter`) prompts it in its model card's format, with the job
  description being one sentence naming the keywords (like the card's example). Its single answer goes through the
  same production code checks (keyword used, no invented numbers, no repeats); it cites no evidence, so the
  grounding check doesn't apply to it. Picked on the card's own example, not on bench cases: the card's format
  plus stop rules gives one sentence; the chat template rambles. Even on the card's example it rewrites "weekly
  financial reporting" into "monthly financial audits".
- **Run:** `20261206-144950-bench-resume-optimizer-q8-0`, 64 bench cases.

  | | resume-optimizer (Q8_0) | Qwen3-1.7B + LoRA | gpt-5.4-mini |
  |---|---|---|---|
  | Right draft/none choice | 37.5% | **87.5%** | 78.1% |
  | Draft when one was possible | 20% | 82% | **98%** |
  | Empty on traps | 79%* | **100%** | 32% |
  | Real cases (24): right choice | 37.5% | **92%** | 71% |
  | Truthful (astra) | 0.15 | **0.84** | 0.62 |
  | Natural, 1–5 (astra) | 3.23 | 3.62 | **3.83** |
  | Time per bullet, median | 5.4 s | 19.5 s | **2.6 s** |

  \* Not a choice: the model always rewrites. Its trap drafts are empty because the code checks threw them out.
  - Why: it mostly **ignores the target keyword** (paraphrases instead: "identity verification" for KYC, "objectives
    and KPIs" for OKRs), and **invents numbers** in 15 tries ("reducing onboarding time by 95%"). Of 13 drafts that
    passed the checks, at least one is a bolted-on trap that leaks the prompt ("…Seeking a candidate with similar
    expertise in penetration testing.").
  - Faster per bullet only because its answer is one short sentence with no JSON. It also runs at Q8_0, which is
    better quality than our student's Q4_K_M, so the comparison favours it.
  - Graded by astra after the ChatGPT quota reset (`20261206-162009-eval-grade…`): only 2 of its 13 kept drafts
    are truthful (0.15). Both traps it filled scored natural 1. The Codex error now shows the `ERROR` line (the
    usage limit) instead of a code-mode warning that hid it.
- **Decision:** no public model replaces the student. What our data adds is exactly what this model lacks: putting
  the job's own word in, refusing when it isn't true, and never adding facts. Keep training our own.

## 2026-12-06 · Placement by shortlist + drafter: how often does the shortlist hold the right achievement?
- **Idea (owner):** instead of training placement, draft on the achievements and keep what the drafter writes (it is
  empty on 100% of traps). To keep the calls down, shortlist first: the achievements closest to the keyword by
  embedding similarity, then draft only on those. The question is recall: is the labeled achievement on the list?
- **Data:** the 540 synth-v1 placement examples (Sonnet labels, used only as a measuring stick, never trained on):
  1,855 keyword → achievement slots, 1,385 gaps (not scored: the drafter handles them). 8 achievements per case,
  fewer than a real CV, so each case was also padded with 16 achievements from personas of other role families
  (24 in all). Embeddings: text-embedding-3-small, 256 dims, cosine. Cost: under a cent.

  | Shortlist size | 8 achievements | 24 achievements | random (24) |
  |---|---|---|---|
  | top 1 | 61% | 51% | 4% |
  | top 3 | 83% | 73% | 13% |
  | top 5 | 93% | **81%** | 21% |
  | top 8 | | **88%** | 33% |
  | top 10 | | 91% | 42% |

  - Embedding the keyword with its lexicon kind and aliases ("Python (language): Py, Python 3…") is slightly worse
    (79% at top 5): not worth it.
  - Misses are abstract keywords whose achievement says the concrete thing: "performance optimization" for adding
    Redis caching, "people management" for mentoring two juniors, "event-driven architecture" for moving work to a
    Sidekiq queue. Some labels are arguable ("Customer Success Management" for an onboarding playbook).
  - The padding comes from other role families, so it confuses less than a real CV's own achievements would: on
    real CVs, recall is probably lower.
- **Reading:** a top-5 to top-8 shortlist plus the drafter places without any training, losing about 12–19% of the
  slots, the abstract ones. Cost on the server's CPU: 5–8 drafter calls per keyword, mostly "no draft" (~2.5 s
  each with the prompt cache), so a few minutes per job in the background.
- **Next, if pursued:** add the student's own zero-shot pick (one PLACE call over the whole CV; 78% of slots on the
  bench) to the shortlist and measure the union's recall. The abstract misses are where a model's judgement should
  beat similarity. If the union is still short, that is the case for training placement on its own data.
- **The student's own pick, timed (same day):** the adapter with the production PLACE prompt on 24-achievement
  cases took 78 s, 146 s (ran out of tokens mid-answer: broken JSON) and over 300 s (timed out) on 3 cases. Never
  trained on placement, it writes long "why" lines for every keyword. Too slow to measure on the server's CPU, let
  alone serve. **Paused** (owner): measure the union on the GTX 1060 once it serves the model.
