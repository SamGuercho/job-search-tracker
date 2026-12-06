# Training the student: from labels to a LoRA adapter

How the first adapter (run `20261206-101428-train-lora---qwen3-1-7b---764`) was trained: the data, the format, the
loss, the loop and the checks, with the code behind each step. How the labels themselves were made is in
[`SYNTHETIC_DATA.md`](SYNTHETIC_DATA.md).

In one line: supervised fine-tuning (SFT) of Qwen3-1.7B with LoRA, the loss on the answer tokens only, on a Modal
L4 GPU, 3 epochs, best validation epoch kept.

| Step | Code |
|---|---|
| Labels → chat examples | [`jobtracker/distill/export.py`](../jobtracker/distill/export.py) (`build`, `run`) |
| The training job (PyTorch, runs on the GPU) | [`jobtracker/distill/lora_job.py`](../jobtracker/distill/lora_job.py) |
| Launch on Modal, budget, save | [`jobtracker/distill/train.py`](../jobtracker/distill/train.py) |

```bash
python -m jobtracker distill export LABEL_RUN   # writes export/{train,val,test,test-unseen}.jsonl, negatives.jsonl, report.json
python -m jobtracker distill train              # [--gpu L4] [--epochs 3] [--lr 2e-4] [--rank 16] [--cap USD]
```

## 1. From labels to training examples

Input: 1,494 teacher labels (DeepSeek Flash), one per case. A case is a CV line plus target keyword(s), with its
person, split and difficulty band. Each label goes through these rules, in order (`export.build`):

| Rule | Kept | Dropped |
|---|---|---|
| Keyword already in the line in another form (hand list `DROP`) | | 3 |
| Draft tagged by the owner: the tag decides | 27 | 5 |
| Draft not tagged: the strict judge decides | 604 | 333 → `negatives.jsonl` (for DPO later) |
| "No draft" where the teacher tried and its checks rejected every try | | 163 |
| "No draft" otherwise (43 owner-tagged, 7 of them failed) | 316 + 36 | 7 |

**983 kept of 1,494.** The cap of 45% "no draft" per split (`NONE_SHARE_MAX`) did not trigger; train is at 34%.

| Split | Examples | With a draft | Use |
|---|---|---|---|
| train | 764 | 504 | gradient updates |
| val | 87 | 51 | choosing the epoch, the first check |
| test / test-unseen | 54 / 78 | 32 / 44 | evaluation only (test-unseen: people never seen in training) |

Why these rules: drafts are the risky output (a false claim on a CV), so each one needs a pass from the judge or
the owner. A "no draft" is the safe answer, so it is kept as is, except in the one pattern where the owner audit
found it wrong half the time (14/26). The judge's failed drafts are not thrown away. With the judge's reasons they
are the "rejected" side of preference pairs for DPO.

## 2. Format: chat JSONL

One example per line, `{"example_id", "messages": [system, user, assistant]}`. A real line, with the system prompt
shortened:

```json
{"messages": [
 {"role": "system", "content": "Rewrite ONE achievement of a CV so it uses the TARGET KEYWORDS, in up to 2 drafts, as JSON ... If no truthful, natural draft can use the keyword, return {\"drafts\": []}."},
 {"role": "user", "content": "ORIGINAL:  Mentored two associate PMs through their first experiment roadmaps.\nOTHER EXISTING WORDINGS:\n(none)\nTARGET KEYWORDS: Mentoring, mentorship\nUSER FACTS (true, may be used): (none)"},
 {"role": "assistant", "content": "{\"drafts\": [{\"evidence\": \"Mentored two associate PMs\", \"lead\": \"\", \"text\": \"Provided mentorship to two associate PMs through their first experiment roadmaps.\", \"edit\": \"swap\", \"swaps\": [{\"phrase\": \"Provided\", \"options\": [\"Delivered\", \"Offered\", \"Gave\"]}]}]}"}
]}
```

- **user:** the production prompt, unchanged (`wording._prompt`). The app calls the student exactly as it calls the
  big model.
- **system:** `export.SYSTEM`, a short rule list (about 160 words). The teacher had a much longer guide with examples.
  The student has to learn that guide from the answers. This is **context distillation**: instructions that were in
  the prompt end up in the weights, so serving needs fewer tokens. It must be served with the same system text
  (`bench --short-prompt` does).
- **assistant:** the exact JSON the app parses (fields evidence, lead, text, edit, swaps). A trap is
  `{"drafts": []}`.

## 3. Tokens and masking

`lora_job.encode`:

```python
prompt = tok.apply_chat_template(messages[:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
p = tok(prompt, add_special_tokens=False)["input_ids"]
a = tok(answer + "<|im_end|>", add_special_tokens=False)["input_ids"]
return {"input_ids": p + a, "labels": [-100] * len(p) + a}
```

- **Same text as at serving time.** The prompt is built by the model's own chat template, with thinking off. Qwen3
  then adds an empty `<think>\n\n</think>\n\n`. This was checked to be token-for-token what llama-server's
  `/apply-template` produces. A mismatch here (say, training without the empty think block) would teach the model
  a prompt it never sees in production.
- **`<|im_end|>` is part of the answer**, so the model learns to stop.
- **`-100` = ignore.** PyTorch's cross-entropy (`ignore_index=-100`) skips those positions.
- `max_len` 1,536 tokens: all 764 examples fit, none were cut.

## 4. The loss

The standard causal-LM cross-entropy, on the answer tokens only:

$$\mathcal{L}(\theta) = -\frac{1}{|A|}\sum_{t \in A} \log p_\theta(x_t \mid x_{<t})$$

where $A$ is the set of answer positions in the batch. The model shifts the labels by one internally: the
code passes `labels=` and reads `.loss` (`lora_job.py`, training loop). Nothing custom: no class weights, no
auxiliary loss.

**Why mask the prompt.** About 85% of each example's tokens are prompt (system rules, CV line). Without masking,
most of the gradient would go to learning to repeat the prompt, which the model never has to write. Masking spends
the whole gradient on the answer.

**A subtlety: the mean is over tokens, not examples.** A "no draft" answer is about 6 tokens, a draft answer about 80.
The decision that matters most, draft or none, is about one token: what follows `{"drafts": [`, either `]` or
`{`. So in the loss that choice weighs very little next to the wording of drafts. This fits the first check:
100% valid JSON, but only 86% the same draft/none choice as the label. Options for later:

- weight that token (or each example equally);
- **DPO** on the negatives, which compares whole answers:

$$\mathcal{L}_\text{DPO} = -\log \sigma\Big(\beta\big[\log\tfrac{\pi_\theta(y_w|x)}{\pi_\text{ref}(y_w|x)} - \log\tfrac{\pi_\theta(y_l|x)}{\pi_\text{ref}(y_l|x)}\big]\Big)$$

  with $y_w$ the kept label and $y_l$ the failed draft.

## 5. LoRA

The 1.7B base weights stay frozen. Each targeted matrix $W$ gets a trainable low-rank update:

$$W' = W + \frac{\alpha}{r}\,BA, \qquad B \in \mathbb{R}^{d\times r},\ A \in \mathbb{R}^{r\times k},\ r = 16,\ \alpha = 32$$

- $B$ starts at zero, so step 0 is exactly the base model; $\alpha/r = 2$ scales the update.
- Targets: all 7 projections of every layer (attention `q, k, v, o`, MLP `gate, up, down`). Adding the MLP
  projections, not only attention, usually matters for learning a new output format.
- About 17M trainable parameters (~1% of the model). The adapter file is about 35 MB.
- Dropout 0.05 on the LoRA path.

Why LoRA rather than full fine-tuning: about 100× fewer parameters to train and store, it fits a cheap GPU, the
base stays shared (llama-server loads the base plus the adapter), and with 764 examples there is little to gain from
updating everything and more risk of overfitting.

## 6. The training loop (plain PyTorch, no `Trainer`)

All in `lora_job.main`:

| Part | What |
|---|---|
| Model | bf16 weights on the GPU, gradient checkpointing (activations recomputed in the backward pass instead of stored: less memory, ~30% slower), `use_cache` off while training |
| Batches | shuffled each epoch; each batch padded to its longest example; padding gets label −100 and attention mask 0 |
| Optimizer | AdamW, lr 2e-4, no weight decay |
| Schedule | linear warm-up over 5% of the steps, then cosine decay to 0: $\text{lr}(s) = \text{lr}_0 \cdot \min(1, \frac{s+1}{w}) \cdot \frac{1}{2}(1+\cos\frac{\pi s}{S})$ |
| Effective batch | 8 × 2 gradient-accumulation steps = 16 examples per update; 48 updates per epoch × 3 epochs = 144 updates |
| Stability | gradient norm clipped at 1.0 |
| Validation | after each epoch, a token-weighted mean loss over val, no gradients |
| Early stopping | the LoRA weights are copied after each epoch; the epoch with the lowest val loss is restored at the end |

The first run:

| Epoch | Train loss | Val loss |
|---|---|---|
| 0 (base model) | — | 1.557 |
| 1 | 0.431 | 0.269 |
| 2 | 0.217 | **0.243** ← kept |
| 3 | 0.169 | 0.246 |

From epoch 2 to 3, train loss keeps falling and val loss rises slightly: the start of overfitting (memorizing the
764 answers rather than the rule). Keeping epoch 2 is early stopping. The large drop at epoch 1 is mostly the format
(the JSON shape, the field order, stopping), which is easy. The remaining loss is mostly the wording.

## 7. Checks and output

- **Greedy val check:** after training, the model answers the 87 val prompts with no sampling and no JSON grammar.
  The results: 100% valid JSON; 86% the same draft/none choice as the label. Of label drafts, 42 got a draft and 9
  got none. Of label "none", 33 got none and 3 got a draft. The 3 drafts on "none" labels are the dangerous
  direction and need reading. The 9 "none" answers on draft labels cost recall only.
- **GGUF:** llama.cpp's `convert_lora_to_gguf.py` converts the PEFT adapter to `adapter.gguf` (f16) for
  `llama-server --lora`.
- **Modal and the ledger** (`train.py`): it builds the image (torch, transformers, peft, llama.cpp's converter),
  ships `lora_job.py`, and refuses to start if 30 minutes would pass `max_usd_gpu`. It records the wall time at the
  `budget.toml` rate (16 minutes, about $0.20 on an L4). It saves the adapter, `metrics.json` and
  `val_answers.jsonl` to `/data/distill/adapters/<run id>/`, and writes the per-epoch losses to `distill.db`.
- **Serving:** the base runs quantized to 4 bits (Q4_K_M) with the f16 adapter on top. Training used the bf16 base,
  so serving differs slightly from training. That is usually harmless for LoRA (QLoRA-style training on a
  quantized base would remove it), and the bench measures the served model as it is.

## 8. What would change it most

Measured against the bar (gpt-5.4-mini), by expected effect:

1. **Fix the draft/none weighting**: per-example loss weights, or DPO on `negatives.jsonl`.
2. **More and cleaner labels**: the owner audit still finds about 17% bad drafts (range 8–35%).
3. **Hyperparameters**, the smallest lever at this data size: rank 8 vs 32, 2 vs 4 epochs, lr 1e-4.
