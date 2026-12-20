# Next goals: measurability and the assistant harness

*Review of 2026-12-19, at commit `2ba5fa2`. **Update (same day): Phase 0 is done (every AI call is traced) and the
assistant suite is built (45 scenarios, not run yet); see the end of Part 3.** Part 1 maps what is measured. Part 2 reviews the assistant's harness
against leading products, frameworks and published guidance, then lists its flaws. Part 3 is a draft plan to discuss.*

---

## Part 1 — Feature cartography: what is evaluated

**Legend:** ✅ evaluated and current · ⚠ partly evaluated, or the eval predates big changes · ❌ not evaluated.
"Traced" means each call shows up in the monitor with its input and output.

### AI features

| # | Feature | Code | AI used | Evaluation today | Status | Traced | Data ready | Stakes |
|---|---|---|---|---|---|---|---|---|
| 1 | **Assistant (chat agent)** | `services/assistant.py` | chat model + 166 tools | 4 replay cases, all about the CV title and summary (2026-11-24). Rule detectors, 👍/👎, monitor review queue | ⚠ 9 commits since. Research, flashcards, rehearsal, study sessions, stories and debriefs have no case | ✅ | Flags in the monitor; 4 frozen cases | High |
| 2 | **Job matching** (requirements vs CV) | `jd_match.py` | structured | `eval matching`: synthetic jobs and CVs from several professions, answer key reviewed by a person, committed. Last run 2026-11-27, 60 runs: recall (required) 0.93, precision 0.94, status accuracy 0.93, **2 false covers**, 8 forbidden hits, stability 0.83 | ✅ 1 change since | in chat only | ✅ `evals/matching/cases.json` | High (truthfulness) |
| 3 | **Variant drafting** (job's word in an achievement) | `wording.py`, `drafter.py` | structured + AI grader | `eval drafting`: 24 real cases, grader for natural, minimal and truthful. 2026-11-27: draft found 28/32, traps refused 14/16, truthful 0.94 | ⚠ 5 commits since: re-run | ✅ draft runs | ✅ local (real data) + distill seeds | High |
| 4 | Keyword placement (`cv.keywords.place`) | `bullet_builder.py` | structured | Only in the distill bench (seed CVs) | ⚠ | in chat only | partial | Medium |
| 5 | New achievement composer (What/How/Result) | `bullet_builder.py` | structured | none | ❌ | in chat only | ❌ | High (CV text) |
| 6 | Summary review and rewrite | `summary.py` | structured | Indirectly, through 2–3 assistant replay cases | ⚠ | in chat only | ❌ | High |
| 7 | CV import (parse a CV file) | `cv_import.py` | structured | none | ❌ | ❌ | ❌ | High (first impression) |
| 8 | Job facts from a web page | `browser.py` FACTS | structured | none | ❌ | ❌ | ❌ | Medium |
| 9 | Company "about" from its site | `browser.py` ABOUT | structured | none | ❌ | ❌ | ❌ | Low |
| 10 | **Application form answers** | `browser.py` ANSWERS | structured | none | ❌ | ❌ | ❌ | High (sent to employers; must not invent) |
| 11 | **Email classification → proposed updates** | `mail.py` | structured | none | ❌ | ❌ | ❌ | High (changes the process graph) |
| 12 | Recording debrief (graded answers, next steps) | `recordings.py` | structured | none | ❌ | ❌ | ❌ | Medium |
| 13 | Interview assumption verdicts | `interviews.py` | structured | none | ❌ | ❌ | ❌ | Medium (feeds later preps) |
| 14 | Practice → capability grouping | `practice.py` | structured | none | ❌ | ❌ | ❌ | Low |
| 15 | Flashcard answer check | `flashcards.py` | structured | 👍/👎 → flags only | ⚠ | ✅ | flags | Medium |
| 16 | **Interview prep pack** (research, exercises, rubrics, flashcards) | `prep.py` | Codex (background) | Flashcard flags only | ❌ 11 commits since 11-27 | usage only | ❌ | High (the training plan rests on it) |
| 17 | Domain research | `research.py` | Codex (background) | none (new today) | ❌ | cards only | ❌ | Medium |
| 18 | Mock interviewer / rehearsal | `rehearsal.py`, `docs/mock-interviewer-prompt.md` | prompt run by the assistant | none | ❌ | as chat | ❌ | Medium |
| 19 | Study sessions (teach / check) | `learning.py` | prompt run by the assistant | none | ❌ | as chat | ❌ | Medium |
| 20 | Conversation compaction | `assistant.py` | structured | none | ❌ | ✅ | ❌ | Medium (lost context = wrong actions) |
| 21 | Distilled drafting student | `distill/` | local model | bench (speed + quality, judge) | ✅ | ✅ | ✅ | — |

### Rule-based features (no AI)

The 48 pytest files check that the code does what it was written to do, on inputs we wrote by hand. They don't say
whether the rules work on the real world: websites, inboxes, company names, people's calendars. Three kinds of
check, then:
- **pytest:** correctness on fixed inputs (we have it);
- **offline eval:** quality on a dataset that looks like real use (precision, recall, accuracy);
- **live metric:** measured in production, because the world changes (sites change their HTML, boards their APIs)
  or because quality only shows in outcomes.

| # | Feature | Code | pytest | Quality question pytest can't answer | Needs | Stakes |
|---|---|---|---|---|---|---|
| R1 | **Email pre-filter** (is it about a tracked application?) | `mail.py` | ✅ 702 lines | **Recall:** an email the filter drops never reaches the model, so a missed rejection or invite is silent. Platforms (Workday, Greenhouse no-reply), name variants, forwarded mails | offline eval on labelled emails, scored together with the AI step (11) | High |
| R2 | **Job fetch from a link** (board APIs, page reading) | `jobs.py`, `web.py` | ✅ 243 lines (fixtures) | Share of real links that come back with the full description, per board and site; breaks silently when a site changes | live metric (success rate per domain, from telemetry) + a set of public links re-checked weekly | High (first step of every application) |
| R3 | **Achievement selection and one-page fit** | `cv_builder.py` | partial | Are the achievements kept the best ones for the job? How far is the page estimate from the real PDF (when there is no LibreOffice/Word, the estimate is all there is)? | offline eval: estimate vs real page count on generated CVs; selection judged against a reviewed choice | High (the CV itself) |
| R4 | **Match score** | `cv_score.py` | ✅ 67 lines | Does the number mean something: does it agree with a recruiter's judgement, and later with which applications get answers? | offline check against human-rated pairs (the matching cases); outcome correlation once there are enough applications | Medium (users decide on it) |
| R5 | **LinkedIn contacts at a company** | `linkedin.py` | ✅ 123 lines | Company name matching on real exports: "Meta" vs "Facebook", "Google DeepMind", "Acme Inc." vs "ACME", former employees | offline eval on synthetic exports with an answer key | Medium (referrals) |
| R6 | **Follow-up rules** (7 / 21 / 30 days, "probably no answer") | `rules.py`, `today.py` | ✅ | Are nudges timely? How often does an application marked "probably no answer" get a reply later? | live metric from the user's own outcomes | Medium |
| R7 | **Readiness score and study scheduling** | `flashcards.py`, `learning.py` | ✅ 179 lines | Is "80 % ready" calibrated against how practice and the real interview went? Do the checks land on the points missed? | live metric (readiness vs practice and debrief scores) | Medium |
| R8 | Logo finder | `logos.py` | ✅ 164 lines (fixtures) | Right logo on real company sites (vs a product icon, a partner logo, a blurry favicon) | small offline set of public sites | Low |
| R9 | Keyword trends | `keyword_trends.py` | ✅ 83 lines | How representative are the sampled boards of the roles the user targets? | review once the trends page exists | Low (not shown yet) |

Pure bookkeeping (process graph, status derivation, analytics funnel, calendar export, storage, users, auth) is
fully specified by its rules: pytest is the right and sufficient check there.

**In short:** R1, R2 and R3 need evals as much as the AI features do. R1 should be scored together with the email
classifier (11), because a user only sees the pair's result. R2 needs a live success-rate metric more than an
offline set.

### What this shows
1. **Only 2 of 20 AI features have a real quality eval** (matching, drafting), and both are three weeks old.
2. **Most AI calls are invisible.** `llm.structured` records a call only inside a telemetry turn
   ([llm.py:135](../jobtracker/services/llm.py:135)). Features run from the web pages (email checks, CV import,
   recording debriefs, form answers, job facts) never open one, so the monitor never sees them. Step 0 is to trace
   every AI call, whatever starts it.
3. **The riskiest untested features are the ones that write or send:** email → process updates (11), form answers
   (10), new achievements (5), prep packs (16). The assistant (1) is the biggest surface and has 4 cases.
4. **Data:** only matching has a committed, reviewed dataset. Every other eval needs its dataset built, from real
   job-board postings and other professions' profiles, never the owner's CV.

5. **Rule-based features need evals too** where they meet the real world: the email pre-filter, job fetching and
   achievement selection with the one-page fit.

Proposed eval priority: **stakes × use × churn**: assistant → email pre-filter + classification (R1 + 11) → job
fetch success rate (R2) → prep pack → form answers → CV selection and fit (R3) → achievement composer and summary
review → CV import → the rest.

---

## Part 2 — The assistant's harness

### 2.1 What we have

A home-made loop in [assistant.py](../jobtracker/services/assistant.py): each registered action becomes a tool,
OpenAI's Responses API by default (`gpt-5.4-mini`), Claude as fallback. Up to 12 model steps per message, up to 8
tool calls in parallel, `confirm=True` actions parked for Approve/Reject, background Codex jobs that post a note back
into the conversation, and detailed telemetry (spans, cost, detectors, flags, eval replay).

**Worth keeping:** the action registry (one function = endpoint = CLI = MCP = tool), approvals with diffs, tools
that propose changes (`proposals`), tools that hand back their own playbook (`rehearsal.prompt`,
`learning.session`), background jobs with completion notes, link checking, and the telemetry and flag pipeline.
These match or beat what most frameworks give.

### 2.2 How leading products build theirs

| Product | What its harness does that ours doesn't |
|---|---|
| **Claude Code** | Small core tool set; **skills** (playbooks the model loads only when relevant); **deferred tools** found by tool search; **subagents** with a clean context that return a short summary; a **todo list** the model keeps and re-reads; **auto-compaction** near the limit; tool output capped (25K tokens) with pagination; persistent memory files; the user can **interrupt and steer** at any time; permission modes; hooks. |
| **ChatGPT** | **Memory across conversations**; **server-side compaction** (`context_management` in the Responses API); connectors and apps loaded on demand rather than all at once; model routing by difficulty. |
| **Manus** | Treats **KV-cache hit rate** as the top production metric: stable prompt prefix, append-only context, no timestamps at the top. Keeps the tool list fixed and **masks** tools instead of adding/removing them. Uses the **file system as memory**, compresses only in restorable ways, **recites its todo list** at the end of the context to keep focus, and **keeps failed attempts** in context so the model learns from them. |
| **Cursor / Codex** | Plan → act → verify loops, long tasks run in the background, the user can queue or interrupt messages. (We already copy the background pattern with Codex jobs.) |

### 2.3 Frameworks compared to ours

| | **Ours** | **Pydantic AI** | **LangGraph** | **OpenAI Agents SDK** | **Google ADK 2** | **Claude Agent SDK** |
|---|---|---|---|---|---|---|
| Providers | OpenAI + Claude, two separate loops | All major, one loop, **one provider-neutral message history** | All (via LangChain) | OpenAI first (others via LiteLLM) | Gemini first | Claude only |
| Typed tools from functions | ✅ registry | ✅ same idea (pydantic) | partly | ✅ | ✅ | ✅ |
| Human approval | ✅ custom | ✅ deferred tools / approvals | ✅ `interrupt()` + resume | ✅ approval-gated tools | ✅ | ✅ permissions |
| Durable runs (survive a crash, resume) | ❌ | ✅ Temporal, DBOS, Prefect | ✅ checkpointers | ✅ Temporal | ✅ (Vertex) | sessions |
| History, trimming, compaction | manual | history processors | state + reducers | sessions (trim / summarise) | sessions | ✅ auto-compaction |
| Tool search / toolsets | ❌ | toolsets, filtered per step | — | — | tool retrieval (Gemini API) | ✅ |
| Tracing | ✅ own (rich) | OpenTelemetry / Logfire | LangSmith | built-in traces | Cloud Trace | OTel |
| Evals | ✅ own runner | `pydantic-evals` | LangSmith | OpenAI evals | ADK eval | — |
| Multi-agent / subagents | Codex jobs only | agent delegation | graphs | handoffs | graphs, fan-out | subagents |

**Reading:** no framework would fix our flaws by itself, and a full migration would throw away the registry,
approvals and telemetry, which are good. **Pydantic AI is the closest fit** (pydantic-native like the registry,
provider-neutral history, approvals as deferred tools, toolsets, OTel). It would be worth it for the loop only, if
we want one history format across providers without writing it ourselves. LangGraph is heavy for one agent with
approvals. Claude Agent SDK would lock us to one provider. **Recommendation: keep the home-made harness and borrow the
patterns below; reconsider Pydantic AI only as the engine of the loop.**

### 2.4 Published guidance, in short

- **Context is a budget.** Performance drops as input grows, even on easy tasks, and drops more when there are
  look-alike distractors (Chroma, "context rot"). Aim for the smallest set of high-signal tokens (Anthropic).
- **Tools:** few and distinct; workflow-level tools rather than one per endpoint; namespaced; return names, not ids;
  a `concise`/`detailed` response format; pagination and truncation; actionable errors; descriptions written like
  onboarding a new hire. "If a human can't say which tool to use, neither can the model." (Anthropic, *Writing tools
  for agents*)
- **Many tools → load them on demand.** Tool search cut upfront tokens from ~77K to ~8.7K and raised tool-selection
  accuracy from 49% to 74% (Opus 4) and 79.5% to 88.1% (Opus 4.5). Recommended past ~10 tools or ~10K tokens of
  definitions. Tool use examples raised complex-argument accuracy from 72% to 90%. (Anthropic, *Advanced tool use*)
  Google offers the same as Tool Retrieval in the Gemini API.
- **System prompt at the right altitude:** neither hard-coded if/else rules nor vague guidance; start small and add
  rules only from observed failures; a few canonical examples beat lists of edge cases.
- **Just-in-time context:** keep references, load details with tools; **compaction** near the limit; **clearing old
  tool results** is the lightest form; **structured notes** for multi-step work; **subagents** for exploration.
- **Cache-friendly layout:** stable prefix, volatile data at the end, append-only (Manus; also how both providers'
  prompt caching works).
- **Evals before changes:** realistic multi-call tasks with verifiable outcomes, held-out sets, track accuracy, tool
  calls, tokens, errors (Anthropic, OpenAI).

### 2.5 The flaws

Ordered by how much I think each explains past failures. Each says what it is, the evidence, and the symptom it
produces.

#### F1 — Every tool, every step: 166 tools, ~32K tokens
[tools()](../jobtracker/services/assistant.py:369) sends every registered action on every model step:
**166 tools, 127K characters of schemas (≈32K tokens)**. 47 are `cv-*`, 15 `company-*`, 10 `mail-*`, 10
`process-*`. Some of them the chat never needs (`push-test`, `push-devices`). The biggest schemas alone are 3–7K
characters (`cv-import-apply`, `profile-update`, `company-update`). Many are endpoint-shaped (get / update / move /
remove per object) rather than task-shaped.
**Symptom:** wrong or missing tool calls, look-alike tools confused (`company.set_cv_summary` vs
`cv.profile.update` vs `cv.headline.update`, which the prompt has to police by hand), cost and latency on every
step. This is exactly the case tool search and consolidation were built for.

#### F2 — One 20K-character system prompt of if/then workflows
[INSTRUCTIONS](../jobtracker/services/assistant.py:39) is ~200 lines: ATS wording, the process graph, CV top,
practice, rehearsal, debriefs, flashcards, research, stories, study sessions, email, referrals, LinkedIn, master CV
structure… Every feature added a paragraph, and all of it competes for attention on every turn, including "Hi".
Rules are hard-coded at low altitude ("call X, then Y, at most 3, never Z") and many exist to undo a past failure.
**Symptom:** instructions ignored as the prompt grows (the `ignored_instruction` and `incomplete_task` flags);
fixing one flow nudges another. The right pattern is already in the code (`rehearsal.prompt`,
`learning.session` return their own playbook): it should be the rule, as **skills** loaded when the task starts.

#### F3 — A small model carries the heaviest prompt
The assistant defaults to `gpt-5.4-mini` ([config.py:73](../jobtracker/config.py:73)), with no reasoning effort set,
facing F1 + F2 (~37K tokens of tools and rules before the conversation). Several guards exist to compensate:
the "announced without acting" nudge, placeholder detection, link repair. The model was never chosen by an eval:
there is no assistant eval large enough to compare models (4 cases).
**Symptom:** behaviour that prompt fixes don't hold. Shrinking the context (F1, F2) and picking the model on an eval
should come before more prompt rules.

#### F4 — Three different shapes of the same conversation
- **OpenAI:** the history lives on OpenAI's servers (`previous_response_id`); we never see what the model sees.
- **Claude:** the history is rebuilt from stored text ([_claude_history](../jobtracker/services/assistant.py:803)).
  Past tool calls become `[tool log]` user lines cut at 2,000 characters, results over 4,000 characters were never
  kept ([_keep](../jobtracker/services/assistant.py:545)), thinking is dropped. The switch to Claude is one-way for
  the rest of the chat.
- **Evals:** [replay()](../jobtracker/services/assistant.py:962) starts a fresh chat with text-only history (no tool
  calls, no results).

**Symptom:** an eval case passing doesn't prove production passes (it tests a different context); after a provider
switch or compaction the model loses facts it had (ids, results) and redoes or guesses. The fix is one
**provider-neutral history that we own** (messages, tool calls, tool results, notes), from which each provider's
request is built, and which evals replay exactly.

#### F5 — Context management is manual and lossy
- Compaction runs only when the user presses **Compact** or types `/compact`
  ([chat.js](../web/js/views/chat.js:316)). Nothing happens automatically near a limit.
- Old tool results are never cleared, so a long chat keeps every CV, prep pack and listing it ever fetched.
- Tool output is cut by a raw character slice at 30,000 characters
  ([_run_tools](../jobtracker/services/assistant.py:532)), often mid-JSON, with no "truncated, ask for page 2" note.
  Eight parallel calls can add ~60K tokens in one step. No tool offers a concise format or pagination.

**Symptom:** long conversations get slower, costlier and less accurate (context rot), and a cut JSON reads as
complete data.

#### F6 — The cached prefix keeps changing
The system prompt contains today's date, the **conversation title**, the profile and the compaction summary
([_instructions](../jobtracker/services/assistant.py:560)). The title changes during a conversation (`chat-set_title`
on every stage change), so the cached prefix after it is invalidated, and with Claude the cached history behind
it too ([claude.py:78](../jobtracker/services/claude.py:78)). The title is in the prompt only to tell the model when
to rename. **Symptom:** cost and latency on every turn after a rename. Volatile facts belong at the end of the
context, not in the prefix.

#### F7 — Each approval is a new turn, and its result comes back as user text
A `confirm` tool returns "waiting_for_user_approval"; when the user taps Approve, the action runs and its result is
sent as a `[system note]` user message that starts a whole new model turn
([resolve](../jobtracker/services/assistant.py:984)), re-sending ~32K tokens of tools. Three proposed wordings =
three approvals = three paid turns, one after the other, with no "approve all". The model is told to stop after
proposing, but the loop doesn't enforce it.
**Symptom:** cost, latency, and the history of a tool call split between a tool result that says "waiting" and a
later user message.

#### F8 — Behaviour patched with regexes
`ANNOUNCE` ([assistant.py:657](../jobtracker/services/assistant.py:657)) detects "I'll fix…" in **English only**,
while replies follow the user's language. Placeholder detection, the nudge, and the detectors' error regexes
(`telemetry/detect.py`) are similar. Link checking is a sound guard and should stay; the others treat symptoms of
F1–F3 and break quietly on a new phrasing or language.

#### F9 — No interruption, no steering, a hard step limit
A turn runs to the end in a worker thread: the user can't stop it or add "no, the other company" while it runs.
After 12 steps it stops with "ask me to continue"
([assistant.py:786](../jobtracker/services/assistant.py:786)), whatever it was doing.

#### F10 — No working state for multi-message workflows
Rehearsals, debriefs, story writing and study sessions run over many messages, and their state (which question
we're on, what was missed, what's left) lives only in the conversation text. After compaction it's a summary line.
Leading harnesses keep a short **plan/todo** the model updates and that is re-shown every step.

#### F11 — No memory across conversations
What the user says in one chat ("never use 'passionate'", "I left Acme for a startup", "I prefer short answers") is
gone in the next, unless it fits a profile field. ChatGPT and Claude both keep cross-chat memory; for a coach that
"learns from your data" this is a gap.

#### F12 — Raw exceptions as tool errors
Failures go back as `TypeError: …` / `ValidationError: …`
([_tool_outcome](../jobtracker/services/assistant.py:423)). The model gets no hint of how to fix the call, and the
detectors have to parse those strings.

#### F13 — The agent eval suite can't guard the harness
Four single-turn cases, all about the CV title/summary, replayed in a context unlike production (F4), no simulated
multi-turn user, no run on each prompt version even though `prompt_version` is tracked. Any harness change today
would be shipped blind. **This is why the eval suite must come first.**

---

## Part 3 — Draft plan (to discuss)

**Phase 0 — See everything.** Trace every AI call wherever it starts (Part 1, point 2). Keep this cartography in the
repo and update it with each feature.

**Phase 1 — Baseline before touching the harness.** An assistant eval suite of ~40 multi-turn scenarios across all
flows (new application, CV fixes, process news, practice, rehearsal, debrief, study, email news, research), on
synthetic profiles from other professions and real postings. Code checks + rubric. Run it on 2–3 models
to get a baseline. Re-run matching and drafting.

**Phase 2 — Fix the harness, measured against Phase 1:**
1. One owned, provider-neutral history; evals replay it exactly (F4).
2. Cache-friendly layout: stable prefix, volatile facts at the end (F6).
3. Tools: drop the ones the chat doesn't need, consolidate endpoint-shaped ones into task tools, load the rest on
   demand (tool search / toolsets by context), concise formats, pagination, actionable errors (F1, F5, F12).
4. Skills: cut the prompt to the core rules; each workflow becomes a playbook loaded when it starts (F2).
5. Automatic context management: clear old tool results, compact near a threshold (F5).
6. Approvals: batch approve, result returned as the tool's result, no extra turn when nothing follows (F7).
7. Pick the chat model on the eval (F3); retire regex guards the eval shows are no longer needed (F8).

**Phase 3 — Product capabilities:** interrupt and steer (F9), a working plan for multi-message flows (F10),
cross-chat memory with the user's approval (F11).

**Status (2026-12-19):**
- Phase 0 ✅ `llm.structured` records every call (a run of its own outside a chat turn); multi-call features group
  their calls (`telemetry.recorded`); Codex prep/research runs and transcriptions are `llm_call` spans; background
  jobs are not flagged too slow. The "Traced" column of Part 1 is now ✅ for every AI feature.
- Phase 1 🟡 the suite exists: `python -m jobtracker eval suite` (runner, judge, report, compare), 4 synthetic
  people (FP&A analyst, mechanical engineer, account executive, product designer), 45 scenarios in 12 flows, built
  with real postings. Baselines (2026-12-19, one run each, judged by gpt-5.4): gpt-5.4-mini 21/45 scenarios,
  gpt-5.4 27/45 at 3× the cost and 1.5× the wait; 15 scenarios fail on both (harness, not model).
  The baseline also found two bugs, fixed: a new job at a tracked company overwrote the application there, and
  an exact name inside a longer one ("Acme" / "Acme Labs") didn't resolve.
- Phase 2 (started 2026-12-20): playbooks + router (services/playbooks.py). The multi-turn activities' rules left
  the long prompt (20.8K → 12.5K characters) and go with each message while the activity lasts; a router call
  picks the activity. `workflow.new_application` returns `fit_warnings` (areas, work model, a title above the
  user's level); company.update / log_update accept a name. gpt-5.4-mini: 21 → 25/45, checks 103 → 112/122,
  cost per turn −19%, but +2.5 s per turn (the router call, whatever its reasoning effort). Still failing:
  telling the user the fit warnings, proposing a CV title without the seniority word, off-topic replies, some
  rubric details.

**Phase 4 — Feature evals** in the Part 1 priority order: email classification, prep pack, form answers, composer and
summary review, CV import.

---

### Sources
- Anthropic — [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) (2025-09-29)
- Anthropic — [Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (2025-09-11)
- Anthropic — [Advanced tool use](https://www.anthropic.com/engineering/advanced-tool-use) (2025-11-24); [Tool search tool docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool)
- Anthropic — [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents); [Code execution with MCP](https://www.anthropic.com/engineering/code-execution-with-mcp); [Managed Agents](https://www.anthropic.com/research/managed-agents)
- OpenAI — [Compaction](https://developers.openai.com/api/docs/guides/compaction); [Agents SDK context management](https://openai.github.io/openai-agents-python/context/); [Session memory cookbook](https://developers.openai.com/cookbook/examples/agents_sdk/session_memory)
- Manus — [Context engineering for AI agents: lessons from building Manus](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus)
- Chroma — [Context rot](https://research.trychroma.com/context-rot)
- Google — [Agent Factory recap: agent harnesses](https://cloud.google.com/blog/topics/developers-practitioners/agent-factory-recap-agent-harnesses-shifting-left-and-autonomous-coding); [Bash-only agent harness (P. Schmid)](https://thenewstack.io/bash-only-agent-harness/); [Tool retrieval commentary](https://hackernoon.com/your-agent-has-500-tools-it-can-only-see-five)
- Framework comparisons — [nomadx](https://nomadx.ae/blog/google-adk-vs-openai-agents-sdk-vs-pydantic-ai-vs-langgraph/), [Langfuse](https://langfuse.com/blog/2025-03-19-ai-agent-comparison), [ecorpit](https://ecorpit.com/ai-agent-frameworks-langgraph-crewai-mastra-pydanticai-2026/) (secondary sources; check versions against each project's docs)
