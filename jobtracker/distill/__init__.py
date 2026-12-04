"""Distilling CV-variant drafting (keyword placement + wording drafts) into a small local model.

Claude is the teacher (labels, judging); the student is an open-weights model served on the home server's CPU by
llama.cpp and fine-tuned on rented GPUs (Modal). Start with distill/README.md: it says how the pieces fit, where
results are and what to do next.

  config.py   run configs (id + hash) and the budget file (distill/budget.toml)
  budget.py   the cost ledger: refuses work over the caps, records Claude and GPU spend
  store.py    distill.db: runs, metrics, costs, examples, predictions, annotations (the monitor reads it)
  journal.py  JOURNAL.md entries and per-run reports
  student.py  calls a llama.cpp server with a JSON schema (the student, any GGUF)
  bench.py    Phase 1: speed and quality of candidate students on the real CPU
  estimate.py cost estimate of a data-generation + training run (`distill estimate`)
  cli.py      python -m jobtracker distill <command>
"""
