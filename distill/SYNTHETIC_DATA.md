# How the synthetic training data was made, and what it teaches

A walk through the dataset behind the first fine-tuned student (2026-12-04 to 2026-12-06): the goal, each step,
what went wrong, how it was fixed, and the ideas from machine learning and NLP that each step relies on. The
numbers come from [JOURNAL.md](JOURNAL.md) and `distill efficiency`. Examples are synthetic (invented personas),
never the owner's CV.

**Contents**
1. [The goal](#1-the-goal)
2. [Why synthetic data, and why grounded in real postings](#2-why-synthetic-data-and-why-grounded-in-real-postings)
3. [Keywords and the lexicon](#3-keywords-and-the-lexicon)
4. [Personas: the inputs](#4-personas-the-inputs)
5. [Splits: keeping the test honest](#5-splits-keeping-the-test-honest)
6. [Case sampling: the hardest problem](#6-case-sampling-the-hardest-problem)
7. [Labels: the teacher runs the production pipeline](#7-labels-the-teacher-runs-the-production-pipeline)
8. [The gate: checking the whole dataset](#8-the-gate-checking-the-whole-dataset)
9. [Measuring label quality: the owner's tags](#9-measuring-label-quality-the-owners-tags)
10. [Changing teacher](#10-changing-teacher)
11. [An LLM judge as a filter](#11-an-llm-judge-as-a-filter)
12. [Label noise: the audit and the "no draft" filter](#12-label-noise-the-audit-and-the-no-draft-filter)
13. [From labels to training examples](#13-from-labels-to-training-examples)
14. [What it cost, and where it was wasted](#14-what-it-cost-and-where-it-was-wasted)
15. [The lessons, in one list](#15-the-lessons-in-one-list)
16. [References](#16-references)

---

## 1. The goal

The app tailors a CV to a job posting. One of its tasks: given one CV line (an *achievement*) and a keyword from
the posting, **rewrite the line so it contains the keyword, changing as little as possible and only if it is
true; otherwise say that nothing fits.** Today `gpt-5.4-mini` does it through an API, with long instructions
(~1,500 tokens).

The project: teach this one task to a **small open model (Qwen3-1.7B) that runs on the home server's CPU**. The
point is to learn fine-tuning on a real task.

Example of the task:

| Input | Good output |
|---|---|
| "Built dashboards in Looker for the sales team" + keyword **BI tools** | "Built dashboards in Looker, our BI tool, for the sales team" (Looker *is* a BI tool: true) |
| "Wrote the test plan for the HL7 upgrade" + **Factory Acceptance Testing** | no draft (related topic, but not what was done) |

The second row is a **trap**: a keyword that sounds close but isn't true for this line. A good model must refuse
it. The zero-shot baseline shows why this matters: untrained Qwen3-1.7B got 42% of the bench cases right, and
`gpt-5.4-mini` itself handles only **42% of the traps** correctly (it tends to insert the keyword anyway).

**Theory: knowledge distillation.** Training a small *student* to copy a large *teacher* is knowledge
distillation (Hinton et al., 2015). Two flavours:

- **Hard labels / sequence-level distillation** (Kim & Rush, 2016): the teacher writes full answers, the student
  is trained on them with the usual next-token cross-entropy. This is what was done here:

  $$\mathcal{L}_{SFT} = -\sum_{t \in \text{answer}} \log p_\theta(y_t \mid y_{<t}, x)$$

  where $x$ is the prompt, $y$ the teacher's answer, and only the answer's tokens count (section 13).
- **Soft labels**: the student also matches the teacher's full probability distribution at each token,
  $\mathcal{L} = \alpha \cdot \mathcal{L}_{CE} + (1-\alpha) \cdot T^2 \cdot KL(p_{teacher}^{(T)} \| p_{student}^{(T)})$,
  with a temperature $T$ that softens both distributions. This needs the teacher's token probabilities, which
  closed APIs don't return, so it's planned only with an open "logit teacher" (README, C2).

## 2. Why synthetic data, and why grounded in real postings

**Challenge.** Fine-tuning needs on the order of a thousand labeled examples (input + correct answer). The owner
has one CV and a handful of real cases, and those are the *evaluation* set: training on them would make the test
meaningless (section 5).

**Solution.** Generate the inputs, and have a strong model label them. But invented data drifts away from reality:
an LLM asked to "invent job keywords" produces fluent, generic, slightly wrong vocabulary. So every input is
**grounded** in real text: **912 real job postings from 142 companies**, fetched from public job boards
(Greenhouse, Lever, Ashby), sampled round-robin across companies so no single employer dominates.

**Theory.**
- **Distribution shift (covariate shift):** a model trained on inputs from distribution $P_{train}(x)$ and used on
  $P_{real}(x)$ degrades when the two differ. Grounding keeps $P_{train}$ close to what the app will really see.
- **Self-Instruct** (Wang et al., 2022) showed that models can generate their own training tasks; the known
  weakness is that the generated data inherits the generator's biases and blind spots. Grounding in real
  documents is the usual counter-measure.

## 3. Keywords and the lexicon

**Step.** A cheap model (Claude Haiku) read each posting and extracted its keywords, each with a kind (skill,
tool, method, domain) and aliases: **9,541 keywords**. They were merged into a **lexicon**: one entry per
lower-cased keyword, with how many postings use it, per role family.

**Challenge.** Most extracted phrases appear once ("cross-functional stakeholder alignment frameworks"). Forced into
a CV line, they read badly, and no recruiter searches for them.

**Solution.** Only **canonical keywords** are used: seen in **at least 2 postings** and **at most 3 words**.

**Theory.**
- **Zipf's law:** in natural language, frequency falls off roughly as $f(r) \propto 1/r$ with rank $r$. A few
  keywords ("SQL", "stakeholder management") are everywhere; a long tail appears once. Frequency thresholds are the
  standard way to cut the tail (the same idea as a minimum count when building a vocabulary).
- **Normalisation / entity canonicalisation:** mapping variants ("A/B testing", "AB tests") to one entry, so
  counts and deduplication work.

## 4. Personas: the inputs

**Step.** Claude Opus wrote **133 personas in 31 role families** (data analyst, SRE, recruiter, nurse manager…),
each with title, seniority, company type and 8 achievements: **1,064 achievements**. The prompt fed each family's
real requirement lines and vocabulary, and asked for explicit style variety (length, verbs, numbers, acronyms)
and specific achievements ("never generic: 'worked on projects', 'improved efficiency'").

**Challenge.** Generated text collapses into one style ("Spearheaded… resulting in a 30% increase…"), which the
student would then copy.

**Solution.** Variety written into the prompt, then *measured* by the gate (section 8): the most common first word
covers 4.2% of achievements, near duplicates 0.09%.

**Theory.**
- **Persona-driven generation** (Ge et al., 2024, "Persona Hub"): conditioning generation on many different
  personas is a simple way to get diverse synthetic data.
- **Mode collapse:** generators favour their most likely outputs, so diversity has to be forced and checked.

## 5. Splits: keeping the test honest

**Step.** Personas were split into **train / val / test / test-unseen**. Test-unseen holds whole **role families**
that never appear in training.

**Why split by persona, not by example.** One persona's 8 achievements share a style and facts. If some go to train
and others to test, the test partly measures memory of that persona: that is **leakage**. The gate checks it
(0 leaking pairs). Test-unseen goes further and measures **generalisation to new domains**.

**Theory.** Train / validation / test splits; **group-wise splitting** (scikit-learn's `GroupKFold` idea) whenever
examples come in correlated groups; **out-of-distribution evaluation** for the unseen families. The owner's real
cases are a separate, never-trained-on evaluation set.

## 6. Case sampling: the hardest problem

A **case** is one (achievement, keyword) pair. Which pairs to make decides what the student learns. The goal: a
**mix** of keywords that truly fit (the model must find a draft) and traps (it must refuse), with traps around
15–45% of the data.

### v1: similarity bands (the pilot, $6.96)

Every achievement and keyword was turned into a vector (OpenAI `text-embedding-3-small`, 256 dimensions), and
keywords were drawn at different **cosine similarities** to the achievement:

$$\cos(u, v) = \frac{u \cdot v}{\|u\| \, \|v\|}$$

The idea: high similarity → likely true, low → trap. **Result: 72% of cases had nothing true to draft.** Labels
by similarity: under 0.4 → 95–100% no draft; 0.5–0.55 → 44%; over 0.55 → 8%. Most cases had landed under 0.5.

### v2: canonical keywords, tighter thresholds ($0.63 check)

Only canonical keywords, "close" = similarity ≥ 0.52. **Still 73% no draft** on a 60-label check.

**Why it failed: similarity measures topic, not truth.** "Factory Acceptance Testing" is close to "wrote the test
plan for the HL7 upgrade" (both are about testing), yet saying the person did factory acceptance testing is false.
Embeddings place texts *about the same subject* near each other; they don't know whether one *implies* the other.

**Theory: similarity vs entailment.** NLP separates **semantic similarity** (how related two texts are) from
**natural language inference** (does text A entail B, contradict it, or neither?; Bowman et al., 2015, the SNLI
dataset). Our task is an entailment question: *does the achievement support the keyword?* No similarity threshold
can answer it.

### v3: a cheap screen, then stratified bands (the fix, $0.23)

1. **Support screen:** for each achievement, its 15 nearest canonical keywords were shown to Haiku, which marked
   each one **supported / near miss / unrelated** (3,261 supported, 7,454 near miss, 5,245 unrelated). Example:
   "Salesforce" in the achievement → *CRM* supported; the HL7 test plan → *Factory Acceptance Testing* near miss.
2. **Bands**, sampled with fixed weights:

   | Band | Keyword | Expected answer | Weight |
   |---|---|---|---|
   | close | one supported keyword | a draft | 58% |
   | pair | two supported, or supported + near miss | a draft (with one or both) | 18% |
   | near | a near miss | **no draft: the hard trap** | 14% |
   | far | own family, similarity < 0.35 | no draft (easy trap) | 6% |
   | other | from another family | no draft (easy trap) | 4% |

**Result: 25% no draft** (from 73%), 1,494 cases.

**Theory.**
- **Hard negative mining:** in retrieval and contrastive learning (e.g. DPR, Karpukhin et al., 2020), the most
  useful negatives are the ones that *look* right. Easy negatives (another field entirely) teach little; the
  "near" band is exactly the hard negatives, and they target the baseline's weakness (42% on traps).
- **Stratified sampling:** fixing the share of each band guarantees the mix, instead of hoping random sampling
  produces it.
- **Model cascades** (FrugalGPT, Chen et al., 2023): a cheap model does the bulk filtering, the expensive model only
  handles what remains. The screen cost $0.23; labeling everything blindly would have wasted far more.
- **Pilot first:** the $7 pilot exposed the 72% problem before the $15 full run would have been spent on it.

## 7. Labels: the teacher runs the production pipeline

**Step.** Each case was labeled by running **the app's own drafting code** (`wording.draft_for`) with the teacher
model in place of `gpt-5.4-mini`:

1. the model writes up to 2 drafts, each with **evidence**: the exact words of the original the keyword names;
2. **code checks** reject a draft that invents numbers, lacks the keyword, cites evidence not in the original, or
   repeats a word the keyword already says ("a CRM pipeline using CRM");
3. a **fact check** (a second model call) asks: is it true, does it read naturally?
4. if every draft was thrown away for a fixable reason, **one retry**, told what was wrong.

Kept drafts became the label; an empty list meant "no draft". Rejected drafts were kept as **negatives**.

**Teacher choice (the bake-off, $4.04).** Six models drafted the same 64 bench cases, Opus judged blind. Sonnet
5.5 (high effort) won: Opus quality at half the price. `gpt-5.4-mini` was measured as the **baseline**: 83%
accuracy, 42% on traps, truthful 0.77.

**Challenge found later (while tagging).** "clinical data analysis" next to "Flatiron data" got no draft: every
try failed the repeat check on "data". 33 of 497 "no draft" labels had this. Two fixes and two relabels later
($0.30), the fact check proved noisy from run to run on such borderline cases, so the iteration stopped.

**Theory.**
- **Generate-then-verify / rejection sampling:** sample candidates, keep the ones a verifier accepts. Labels are as
  good as the verifier; the code checks are cheap and exact, the fact check covers what code can't judge.
- **Batch API and prompt caching:** half price for asynchronous jobs, and the long shared instructions cached
  across requests. The v3 batches cost $0.0085 per label instead of $0.017 sync.

## 8. The gate: checking the whole dataset

Before use, a report measured the dataset as a whole, with pass/fail thresholds:

| Check | Why | Result |
|---|---|---|
| near-duplicate share (cosine > 0.93) | the same example twice teaches nothing, and inflates the test | 0.09% |
| top first-word share | style collapse ("Spearheaded…") | 4.2% |
| largest family share | balance across professions | 4.1% |
| no-draft share, 15–45% | the trap mix (section 6) | 33% |
| leaking pairs between splits | an honest test (section 5) | 0 |
| label yield | broken calls, unparsable outputs | 100% |

**Theory.** **Diversity metrics** such as distinct-n (Li et al., 2016: the share of unique n-grams) and
duplicate rates; **model collapse** (Shumailov et al., 2024): models trained repeatedly on generated data lose the
rare cases and converge to a bland average. Measuring diversity is the cheap insurance.

## 9. Measuring label quality: the owner's tags

The gate checks *shape*, not *correctness*. For that, the owner tagged teacher labels in the monitor's Tag tab
(ok / bad + a reason), 80 to start.

**The tagging rules, and why they are one-sided.** An unsure draft is *bad*; an unsure "no draft" is *ok*.
Broader is fine ("Salesforce" → "CRM"), a neighbouring activity is not; hedge verbs ("supporting X") still claim
X; a purpose is not a result.

**Theory: cost-sensitive decisions.** The two errors don't cost the same. A false draft reaches a CV and can embarrass
the user; a missed draft costs a little ATS visibility. With costs $c_{FP} \gg c_{FN}$, the threshold that
minimises expected cost

$$E[\text{cost}] = c_{FP} \cdot FP + c_{FN} \cdot FN$$

moves towards refusing. The one-sided rule is that threshold, written for a human.

**Result.** 14 of 80 Sonnet labels bad (17.5%), all in the close and pair bands.

## 10. Changing teacher

**What happened.** The Claude judge batch was refused, the organisation was suspended, then disabled: Claude's
outputs couldn't be used for training until Anthropic reviews it. The 1,494 Sonnet labels are kept but unused.

**Solution.** **DeepSeek**, whose API terms explicitly allow using outputs to train other models. Two DeepSeek
models labeled **the same 80 cases** the owner had tagged, and the owner tagged their labels too:

| | Sonnet 5.5 | DeepSeek Flash | DeepSeek V4 Pro |
|---|---|---|---|
| bad labels | 14 (17.5%) | 19 (24%) | 17 (21%) |
| typical fault | — | inflated roles ("Owned", "Drove") | clumsy wording |
| cost of the 80 | — | ~$0.12 | ~$0.72 |

**Theory.** A **paired comparison**: the same inputs for every teacher remove the case-difficulty variance, so a
small sample (80) still separates them. Flash was chosen: a little worse, six times cheaper, and a judge would
filter it (next section).

**Lesson.** Provider policy is a real dependency: choose a teacher whose terms explicitly allow distillation,
before spending on it. And prompts should state the task only (see JOURNAL, 2026-12-05).

## 11. An LLM judge as a filter

**Idea.** Have a model review every label as the owner would, and drop the ones it fails. First, **measure the
judge** against the owner's 157 tags (the *gold* labels).

**Theory: the judge is a classifier, measured like one.** With "bad" as the positive class:

| | judge says bad | judge says ok |
|---|---|---|
| owner said bad | true positive (caught) | false negative (missed: goes into training) |
| owner said ok | false positive (false alarm: good data lost) | true negative |

- **Recall** on bad labels (we called it "caught") $= TP / (TP + FN)$.
- **False alarm rate** $= FP / (FP + TN)$.
- **Cohen's kappa** corrects raw agreement for chance: $\kappa = \frac{p_o - p_e}{1 - p_e}$, where $p_o$ is
  observed agreement and $p_e$ the agreement two raters would reach by chance given how often each says "bad".

**Results (DeepSeek V4 Pro as judge):**

| Judge | Caught (recall) | False alarms | κ |
|---|---|---|---|
| v1: the tagger's rules, one overall verdict | 24/50 (48%) | 14/107 (13%) | — |
| **strict-1: a check per draft, the verdict computed from the checks** | **40/50 (80%)** | 27/107 (25%) | 0.50 |
| astra (Codex), same strict prompt | 47/50 (94%) | 41/107 (38%) | 0.46 |

How κ comes out for strict-1: agreement $p_o = (80 + 40)/157 = 0.76$; chance $p_e = (107 \cdot 90 + 50 \cdot 67)/157^2 = 0.53$; so
$\kappa = (0.76 - 0.53)/(1 - 0.53) = 0.50$, "moderate" agreement.

**What made the difference: decomposition.** v1 asked for one overall verdict and was lenient. strict-1 asks, for
each draft, separate yes/no questions (true? natural? minimal? uses the keyword? any doubt?) and **code** derives the
verdict: any failed check or any doubt fails the label. This is the idea behind **checklist evaluation** and
G-Eval (Liu et al., 2023): small, concrete questions are judged more reliably than one big one. The known LLM-judge
biases (Zheng et al., 2023: leniency, self-preference, position) are why the judge was calibrated on gold tags before
being trusted.

**Trade-off chosen.** Target before measuring: catch at least 3 in 4 bad labels, lose at most a third of the good
ones. strict-1 met it; astra catches more but throws away too much good data, so it is kept for the benchmark only.

## 12. Label noise: the audit and the "no draft" filter

**Filter applied.** Flash labeled all 1,494 cases; the judge passed 639 of its 972 drafts.

**Audit.** The owner tagged **50 random examples of the final training file**: 10 bad (20%).

**Theory: estimating a rate from a sample.** 5 bad drafts out of 29 is 17%, but with $n = 29$ the uncertainty is
large. The **Wilson interval** gives the 95% range:

$$\frac{\hat p + \frac{z^2}{2n} \pm z\sqrt{\frac{\hat p(1-\hat p)}{n} + \frac{z^2}{4n^2}}}{1 + \frac{z^2}{n}}, \quad z = 1.96$$

For $\hat p = 5/29$: **7.6% to 34.6%**. So "about 1 in 6, possibly 1 in 3" is the honest statement.

**The "no draft" finding.** 5 of 21 "no draft" labels were wrong: a good draft existed. Across all the owner's tags (201):

| "No draft" label | wrong |
|---|---|
| the teacher wrote nothing at all | 0 / 31 |
| the teacher wrote drafts, its checks rejected them all | 14 / 26 |

The label's **history** says how reliable it is: when the teacher tried and its own checks threw the tries away,
the label is often a lost good draft. Rule: drop those (163 labels) unless the owner tagged them.

**Theory.** **Learning with noisy labels**: wrong labels teach wrong behaviour, here "give up too often", the
opposite of what beats the baseline. **Confident learning** (Northcutt et al., 2021) finds likely-wrong labels from
signals of uncertainty and removes them before training. Our signal is cruder (did the pipeline struggle?) but the
principle is the same: prune by evidence of uncertainty, keep what is clean.

## 13. From labels to training examples

**Format.** Each example is a chat: **system** = a short, task-only instruction (~160 words, instead of the
~1,500-token production prompt), **user** = the production prompt's input block (original, keywords), **assistant**
= the drafts as JSON.

**Why a short prompt.** The rules are learned from the examples, so the student doesn't need them spelled out. This
is **context distillation** (Askell et al., 2021; Snell et al., 2022): train the model so it behaves as if a long
prompt were there, then drop the prompt. On a CPU, reading the prompt is the slowest part, so this is also the main
speed win.

**Answer-only loss.** The prompt's tokens get label $-100$ (ignored), so the loss of section 1 only counts the
answer: the model learns to answer, not to reproduce prompts.

**Same template as serving.** Qwen3 adds an empty `<think></think>` block when thinking is off. The training text
was built with the same chat template and checked against what llama-server actually renders; a mismatch would mean
training on one format and serving another.

**Balance and the rest.** "No draft" was capped at 45% per split (34% in train after the filter). Final files:
**764 train, 87 val**, 54 test, 78 test-unseen, plus **338 negatives** (judge-failed drafts with reasons).

**Theory, for later: DPO.** The negatives allow **Direct Preference Optimization** (Rafailov et al., 2023): for a
prompt $x$, a preferred answer $y_w$ and a rejected one $y_l$,

$$\mathcal{L}_{DPO} = -\log \sigma\left(\beta \log \frac{\pi_\theta(y_w|x)}{\pi_{ref}(y_w|x)} - \beta \log \frac{\pi_\theta(y_l|x)}{\pi_{ref}(y_l|x)}\right)$$

It teaches what *not* to write ("Drove product adoption" when customers used one feature), which cross-entropy on
good answers alone can't.

**Training (Phase 4).** **LoRA** (Hu et al., 2021): the base weights $W$ stay frozen and a low-rank update is
learned, $W' = W + \frac{\alpha}{r} BA$ with $B \in \mathbb{R}^{d \times r}$, $A \in \mathbb{R}^{r \times k}$,
$r = 16$. That is ~17M trainable parameters instead of 1.7B, a 35 MB adapter. Validation loss went from 1.557 to
0.243 after 2 epochs; the third epoch started to overfit (0.246), so epoch 2 was kept (**early stopping** on
validation loss).

## 14. What it cost, and where it was wasted

From `distill efficiency` (real cost, DeepSeek at its off-peak price):

| Where the money went | $ | Share |
|---|---|---|
| In the training data | 10.58 | 35% |
| Exploration that informed a decision | 4.35 | 14% |
| Tested, could not be used (Claude teachers) | 3.40 | 11% |
| Made, then thrown away and redone | 11.55 | 38% |
| Paid for, nothing saved | 0.64 | 2% |
| **Total** | **30.53** | |

The cheapest steps were the most durable: postings, keywords, personas and the screen cost **$2.34** and carried
straight into the final data. The expensive losses were labels: the pilot's ($4.88, bad sampling) and Sonnet's
($6.37, a policy block). Of 1,494 Flash labels, 983 (66%) survived the filters.

## 15. The lessons, in one list

1. **Ground synthetic inputs in real data**; invented inputs drift (section 2).
2. **Similarity is not truth.** Use an entailment-style screen to build positives and hard negatives (section 6).
3. **Pilot small, measure, then scale.** The $7 pilot found the 72% trap problem (section 6).
4. **Measure the dataset (gate) and the labels (owner tags) separately**: shape and correctness are different
   questions (sections 8–9).
5. **Write the error costs into the rules**: one-sided tagging is a cost-sensitive threshold (section 9).
6. **Calibrate any judge on gold labels** before trusting it, and decompose its questions (section 11).
7. **A label's history predicts its reliability** (section 12).
8. **Audit the final file with a random sample**, and report the interval, not just the rate (section 12).
9. **Check provider terms before choosing a teacher**; keep prompts to the task (section 10).
10. **Save results as they are made**: a budget stop cost a whole trial once (section 14).

## 16. References

- Hinton, Vinyals, Dean (2015). *Distilling the Knowledge in a Neural Network.*
- Kim, Rush (2016). *Sequence-Level Knowledge Distillation.*
- Wang et al. (2022). *Self-Instruct: Aligning Language Models with Self-Generated Instructions.*
- Ge et al. (2024). *Scaling Synthetic Data Creation with 1,000,000,000 Personas.*
- Bowman et al. (2015). *A large annotated corpus for learning natural language inference* (SNLI).
- Karpukhin et al. (2020). *Dense Passage Retrieval for Open-Domain Question Answering* (hard negatives).
- Chen, Zaharia, Zou (2023). *FrugalGPT: How to Use Large Language Models While Reducing Cost and Improving
  Performance.*
- Li et al. (2016). *A Diversity-Promoting Objective Function for Neural Conversation Models* (distinct-n).
- Shumailov et al. (2024). *AI models collapse when trained on recursively generated data.*
- Zheng et al. (2023). *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena.*
- Liu et al. (2023). *G-Eval: NLG Evaluation using GPT-4 with Better Human Alignment.*
- Cohen (1960). *A Coefficient of Agreement for Nominal Scales* (kappa).
- Wilson (1927). *Probable Inference, the Law of Succession, and Statistical Inference.*
- Northcutt, Jiang, Chuang (2021). *Confident Learning: Estimating Uncertainty in Dataset Labels.*
- Askell et al. (2021). *A General Language Assistant as a Laboratory for Alignment* (context distillation).
- Snell, Klein, Zhong (2022). *Learning by Distilling Context.*
- Rafailov et al. (2023). *Direct Preference Optimization: Your Language Model is Secretly a Reward Model.*
- Hu et al. (2021). *LoRA: Low-Rank Adaptation of Large Language Models.*
