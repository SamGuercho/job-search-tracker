"""Phase 4: a LoRA adapter for the student, trained on a Modal GPU from the files of `distill export`.

    python -m jobtracker distill train [--gpu L4] [--epochs 3] [--lr 2e-4] [--rank 16] [--cap USD]

- Needs MODAL_TOKEN_ID and MODAL_TOKEN_SECRET in the environment (the server's .env) and max_usd_gpu > 0 in
  distill/budget.toml. The GPU time is recorded at the rate in that file (wall time of the whole call, start-up
  included, so the ledger errs high).
- The job itself is lora_job.py, shipped to the GPU as a file; the image installs torch, transformers, peft and
  llama.cpp's converter.
- Output, in distill/adapters/<run id>/: the PEFT adapter, adapter.gguf (for `llama-server --lora`), metrics.json
  and val_answers.jsonl (the validation prompts answered greedily). The run's metrics go to distill.db.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import store
from .budget import BudgetExceeded, Ledger, load_caps
from .gen import DATASET, ddir

GPU = "L4"   # 24 GB, bf16; plenty for a 1.7B LoRA, the cheapest Modal GPU that fits
PACKAGES = ["torch==2.15.0", "transformers==5.26.0", "peft==0.22.0", "accelerate==1.16.0", "huggingface_hub",
            "safetensors", "sentencepiece", "numpy", "gguf==0.19.0"]
TIMEOUT_S = 3 * 3600


def _read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def modal_remote(gpu: str):
    """A callable (train, val, cfg) -> result that runs lora_job.main on a Modal GPU."""
    import modal
    job = Path(__file__).with_name("lora_job.py")
    image = (modal.Image.debian_slim(python_version="3.13")
             .apt_install("git")
             .pip_install(*PACKAGES)
             .run_commands("git clone --depth 1 https://github.com/ggml-org/llama.cpp /llama.cpp")
             .add_local_file(str(job), "/root/lora_job.py"))
    app = modal.App("distill-train")

    @app.function(image=image, gpu=gpu, timeout=TIMEOUT_S, serialized=True)
    def train_remote(train, val, cfg):
        import sys
        sys.path.insert(0, "/root")
        import lora_job
        return lora_job.main(train, val, cfg)

    def call(train, val, cfg):
        with modal.enable_output(), app.run():
            return train_remote.remote(train, val, cfg)
    return call


def run(gpu: str = GPU, cfg: dict | None = None, cap_usd: float | None = None, progress=print, remote=None) -> dict:
    folder = ddir() / "export"
    train, val = _read(folder / "train.jsonl"), _read(folder / "val.jsonl")
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    conn = store.connect()
    caps = load_caps()
    if cap_usd is not None:
        caps.max_usd_gpu = cap_usd
    from .lora_job import DEFAULTS
    full = {**DEFAULTS, **(cfg or {})}
    ledger = Ledger.start(conn, "train", f"LoRA · {full['base'].split('/')[-1]} · {len(train)}",
                          {"gpu": gpu, "train": len(train), "val": len(val), "label_run": report.get("label_run"),
                           "export_counts": report.get("counts"), **full}, caps, DATASET)
    status, note, out, seconds = "done", "", None, 0.0
    try:
        ledger.check("gpu", ledger.gpu_usd(gpu, 1800))   # refuse to start if half an hour would pass the cap
        progress(f"training on Modal ({gpu}): {len(train)} train, {len(val)} val")
        start = time.time()
        try:
            out = (remote or modal_remote(gpu))(train, val, full)
        finally:
            seconds = time.time() - start
            usd = ledger.record_gpu(gpu, seconds)
            progress(f"GPU time {seconds / 60:.1f} min, ${usd:.2f} at the budget.toml rate")
        m = out["metrics"]
        from jobtracker import config
        dest = config.DISTILL_DIR / "adapters" / ledger.run_id
        dest.mkdir(parents=True, exist_ok=True)
        for name, data in out["files"].items():
            (dest / name).write_bytes(data)
        (dest / "metrics.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
        with open(dest / "val_answers.jsonl", "w", encoding="utf-8") as f:
            for a in out["val_answers"]:
                f.write(json.dumps(a, ensure_ascii=False) + "\n")
        for h in m["history"]:
            store.log_metrics(conn, ledger.run_id, h["epoch"],
                              {k: v for k, v in h.items() if k != "epoch" and isinstance(v, (int, float))})
        store.log_metrics(conn, ledger.run_id, m["best_epoch"], {"val_json_ok": m["val_json_ok"],
                                                                 "val_same_draft_or_none": m["val_same_draft_or_none"]})
        note = (f"best epoch {m['best_epoch']}, val loss {min(h['val_loss'] for h in m['history'][1:])}, "
                f"JSON ok {m['val_json_ok']:.0%}, same draft/none choice {m['val_same_draft_or_none']:.0%}; {dest}")
        progress(note)
    except BudgetExceeded as e:
        status, note = "stopped", str(e)
        progress(f"Budget stop: {e}")
    except BaseException as e:
        status, note = "error", f"{type(e).__name__}: {e}"
        raise
    finally:
        spent = ledger.spent()
        store.end_run(conn, ledger.run_id, status, note)
        conn.close()
    return {"run_id": ledger.run_id, "status": status, "note": note, "gpu_minutes": round(seconds / 60, 1),
            "spent_usd": round(spent, 2)}
