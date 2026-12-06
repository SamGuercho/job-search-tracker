"""The training job that runs on a Modal GPU (shipped as a file, imported there; nothing of jobtracker is needed).

main(train, val, cfg) fine-tunes a LoRA adapter on the chat examples of `distill export`, keeps the epoch with the
lowest validation loss, answers the validation prompts greedily as a first check, and converts the adapter to GGUF
for llama.cpp (`llama-server --lora`). It returns the files as bytes and the metrics.

The text is built exactly as llama-server builds it at serving time: the model's chat template on system + user
with the generation prompt and thinking off (Qwen3 adds an empty think block), then the answer and <|im_end|>.
Only the answer's tokens are trained on.
"""
from __future__ import annotations

import json
import math
import subprocess
import time
from pathlib import Path

DEFAULTS = {"base": "Qwen/Qwen3-1.7B", "epochs": 3, "lr": 2e-4, "batch": 8, "accum": 2, "rank": 16, "alpha": 32,
            "dropout": 0.05, "max_len": 1536, "warmup": 0.05, "seed": 7, "max_new_tokens": 400,
            "targets": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]}
END = "<|im_end|>"


def encode(tok, messages: list[dict], max_len: int) -> dict | None:
    """input_ids and labels (-100 on the prompt) for one example; None if it is too long."""
    prompt = tok.apply_chat_template(messages[:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
    p = tok(prompt, add_special_tokens=False)["input_ids"]
    a = tok(messages[-1]["content"] + END, add_special_tokens=False)["input_ids"]
    if len(p) + len(a) > max_len:
        return None
    return {"input_ids": p + a, "labels": [-100] * len(p) + a}


def main(train: list[dict], val: list[dict], cfg: dict | None = None, log=print) -> dict:
    import torch
    from huggingface_hub import snapshot_download
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    cfg = {**DEFAULTS, **(cfg or {})}
    torch.manual_seed(cfg["seed"])
    start = time.time()
    base_dir = snapshot_download(cfg["base"])
    tok = AutoTokenizer.from_pretrained(base_dir)
    pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    model = AutoModelForCausalLM.from_pretrained(base_dir, dtype=torch.bfloat16).to("cuda")
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model.config.use_cache = False
    model = get_peft_model(model, LoraConfig(r=cfg["rank"], lora_alpha=cfg["alpha"], lora_dropout=cfg["dropout"],
                                             target_modules=cfg["targets"], task_type="CAUSAL_LM"))
    enc = lambda rows: [e for e in (encode(tok, r["messages"], cfg["max_len"]) for r in rows) if e]  # noqa: E731
    tr, va = enc(train), enc(val)
    log(f"examples: train {len(tr)} of {len(train)}, val {len(va)} of {len(val)} (the rest too long)")

    def batches(rows, size, shuffle):
        order = torch.randperm(len(rows)).tolist() if shuffle else list(range(len(rows)))
        for i in range(0, len(order), size):
            chunk = [rows[j] for j in order[i:i + size]]
            n = max(len(r["input_ids"]) for r in chunk)
            ids = torch.full((len(chunk), n), pad)
            lab = torch.full((len(chunk), n), -100)
            att = torch.zeros((len(chunk), n), dtype=torch.long)
            for k, r in enumerate(chunk):
                L = len(r["input_ids"])
                ids[k, :L], lab[k, :L], att[k, :L] = torch.tensor(r["input_ids"]), torch.tensor(r["labels"]), 1
            yield ids.cuda(), lab.cuda(), att.cuda()

    def val_loss():
        model.eval()
        total, count = 0.0, 0
        with torch.no_grad():
            for ids, lab, att in batches(va, cfg["batch"], False):
                out = model(input_ids=ids, attention_mask=att, labels=lab)
                n = int((lab[:, 1:] != -100).sum())
                total, count = total + float(out.loss) * n, count + n
        model.train()
        return total / max(count, 1)

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=cfg["lr"], weight_decay=0.0)
    steps = math.ceil(len(tr) / cfg["batch"] / cfg["accum"]) * cfg["epochs"]
    warm = max(1, int(steps * cfg["warmup"]))
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / warm) * 0.5 * (1 + math.cos(math.pi * min(1.0, s / steps))))
    history, best, best_state = [{"epoch": 0, "val_loss": round(val_loss(), 4)}], None, None
    log(f"epoch 0: val loss {history[0]['val_loss']}")
    model.train()
    step = 0
    for epoch in range(1, cfg["epochs"] + 1):
        losses = []
        for i, (ids, lab, att) in enumerate(batches(tr, cfg["batch"], True)):
            loss = model(input_ids=ids, attention_mask=att, labels=lab).loss / cfg["accum"]
            loss.backward()
            losses.append(float(loss) * cfg["accum"])
            if (i + 1) % cfg["accum"] == 0:
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                opt.step()
                sched.step()
                opt.zero_grad()
                step += 1
        v = val_loss()
        history.append({"epoch": epoch, "train_loss": round(sum(losses) / len(losses), 4), "val_loss": round(v, 4)})
        log(f"epoch {epoch}: train loss {history[-1]['train_loss']}, val loss {history[-1]['val_loss']}")
        if best is None or v < best:
            best = v
            best_state = {k: t.detach().clone() for k, t in model.state_dict().items() if "lora_" in k}
    model.load_state_dict(best_state, strict=False)
    best_epoch = min(history[1:], key=lambda h: h["val_loss"])["epoch"]

    # a first check: the validation prompts answered greedily (llama-server adds a JSON grammar; here, none)
    model.eval()
    model.gradient_checkpointing_disable()
    model.config.use_cache = True
    tok.padding_side = "left"
    answers = []
    with torch.no_grad():
        for i in range(0, len(val), 16):
            prompts = [tok.apply_chat_template(r["messages"][:-1], tokenize=False, add_generation_prompt=True,
                                               enable_thinking=False) for r in val[i:i + 16]]
            b = tok(prompts, return_tensors="pt", padding=True, add_special_tokens=False).to("cuda")
            out = model.generate(**b, max_new_tokens=cfg["max_new_tokens"], do_sample=False, pad_token_id=pad)
            answers += tok.batch_decode(out[:, b["input_ids"].shape[1]:], skip_special_tokens=True)
    checks = []
    for r, a in zip(val, answers, strict=True):
        try:
            got = json.loads(a.strip())["drafts"]
            ok = True
        except (ValueError, KeyError, TypeError):
            got, ok = None, False
        want = json.loads(r["messages"][-1]["content"])["drafts"]
        checks.append({"example_id": r.get("example_id", ""), "json_ok": ok,
                       "same_choice": ok and bool(got) == bool(want), "answer": a.strip()[:2000]})
    n = max(len(checks), 1)
    metrics = {"history": history, "best_epoch": best_epoch, "train_examples": len(tr), "val_examples": len(va),
               "val_json_ok": round(sum(c["json_ok"] for c in checks) / n, 3),
               "val_same_draft_or_none": round(sum(c["same_choice"] for c in checks) / n, 3),
               "minutes": round((time.time() - start) / 60, 1), "config": cfg}
    log(json.dumps({k: v for k, v in metrics.items() if k != "config"}))

    out_dir = Path("/tmp/adapter")
    model.save_pretrained(out_dir)
    gguf = out_dir / "adapter.gguf"
    subprocess.run(["python", "/llama.cpp/convert_lora_to_gguf.py", str(out_dir), "--base", base_dir,
                    "--outtype", "f16", "--outfile", str(gguf)], check=True)
    files = {p.name: p.read_bytes() for p in out_dir.iterdir() if p.is_file()}
    return {"files": files, "metrics": metrics, "val_answers": checks}
