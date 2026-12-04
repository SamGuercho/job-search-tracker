# Next step

**Phase 1: choose the student.** First measurement (JOURNAL, 2026-12-04): a 1.7B model reads prompts at
~37 tok/s and generates at ~7–11 tok/s on this CPU, so **4B is out** and candidates are 0.6B–1.7B (0.6B, 1B, 1.7B).
The zero-shot quality run takes ~1.5 h at production prompt length: run it at night or off the server.
The benchmark is free, apart from a few cents if the judge is used.

1. On the server, create `C:\JobSearch\models` and download the candidate GGUFs (Q4_K_M). Prefer official repos
   when they publish Q4_K_M, otherwise bartowski or unsloth. First check Hugging Face for newer small models
   (Qwen, Gemma, SmolLM, Phi, Llama) and add any that are relevant.

   | Model | Approximate download size |
   |---|---|
   | Qwen3-0.6B | 0.4 GB |
   | Qwen3-1.7B | 1.1 GB |
   | Qwen3-4B | 2.5 GB |
   | SmolLM3-3B | 1.9 GB |
   | Gemma-3-1B | 0.8 GB |
   | Gemma-3-4B | 2.5 GB |
   | Llama-3.2-3B | 2.0 GB |
   | Phi-4-mini | 2.4 GB |

2. For each model, at a quiet time (the server also runs the app and another one):
   1. Start `llama-server` in Docker (README → Commands).
   2. Open the tunnel.
   3. Run `python -m jobtracker distill bench --url http://127.0.0.1:8090 --model <name>`, first with
      `--speed-only` to discard models that are too slow.
   4. Stop the container.
3. Compare in the monitor (`#/distill`) and in `runs/*/report.md`. Keep the 2 best models that fit within 30 s per
   bullet, preferring Qwen3 when scores are close (see README: the soft labels need a same-family logit teacher).
4. Write the decision in JOURNAL.md, then build Phase 2 (teacher bake-off, with astra via Codex as a candidate).

**To do: maintenance windows on the server** (asked 2026-12-04). Heavy CPU work on the home server (benchmarks,
quality runs, later batch drafting) slows the app and the other app for their users.
- Declare the allowed windows in `distill/budget.toml`, for example weekend days and nights.
- `distill bench` and other heavy commands warn, or wait, outside a window unless `--now` is given.
- The monitor shows when heavy runs happened next to the app's traffic, so the windows can be checked against real
  usage.
