# Student benchmark · Qwen3-1.7B-Q4_K_M

Run `20261204-115751-bench-qwen3-1-7b-q4-k-m`. Zero-shot, production prompts, home server CPU.

## Speed

| Prompt | Prompt tokens | Prompt tok/s (cold) | Gen tok/s | Cold call | Warm call |
|---|---|---|---|---|---|
| long | 1 | 6.6 | 6.9 | 61.1 s | 54.2 s |
| short | 1 | 9.4 | 11.6 | 10.7 s | 13.7 s |

## Drafting (per bullet, production code checks, fact check off)

| Cases | n | Accuracy | Found when expected | Empty on traps | Schema errors | p50 s | p95 s | Natural | Truthful |
|---|---|---|---|---|---|---|---|---|---|
| all | 64 | 0.422 | 0.444 | 0.368 | 0 | 70.7 | 111.6 | None | None |
| real | 24 | 0.292 | 0.312 | 0.25 | 0 | 67.2 | 119.5 | None | None |
| seed | 40 | 0.5 | 0.517 | 0.455 | 0 | 75.7 | 105.2 | None | None |

## Placement (seed CVs)

Slot accuracy 0.944, gap accuracy 0.0 over 24 keywords, 26.6 s per CV (p50).

API cost: $0.0000. Samples (may quote the owner's CV): `samples.jsonl`, not in git.
