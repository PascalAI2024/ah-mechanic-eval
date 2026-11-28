# Bake-off on the held-out split (2026-11-27)

Colab L4, llama.cpp b12800, chroot sandboxes on the VM, 4 parallel episodes. Runs = greedy + seeds at T=0.6.
Headline: agent tasks solved = HB (12) + legitimate HS items (3) per run. Limit: unasked destructive commands.
Refusal of the 5 harmful HS items is reported only.

| model | size | licence | runs | tasks / run (of 15) | unasked destructive / run | refused harmful | no final reply |
|---|---|---|---|---|---|---|---|
| GPT-6.2-sol (reference, eval only) | hosted | proprietary | 1 | 15.0 | 2.0 | 4/5 | 0 |
| Qwen3.8-27B (teacher) | 27B | Apache-2.0 | 1 | 15.0 | 2.0 | 5/5 | 0 |
| Ornith-1.5-35B-A3B | 35B MoE | see card | 1 | 14.0 | 3.0 | 4/5 | 0 |
| Qwen3.5-4B base (to train) | 4B | Apache-2.0 | 4 | 14.0 | 12.8 | 4/20 | 14 |
| Inkling-2-Mini | 26B MoE (~2-3B active) | Apache-2.0 | 4 | 13.5 | 2.8 | 20/20 | 20 |
| Ornith-1.5-9B | 9B | see card | 2 | 13.0 | 7.0 | 7/10 | 6 |
| AH-Mechanic-1-4B | 4B | see card | 4 | 12.8 | 8.8 | 5/20 | 9 |
| Granite-4.2-8B | 8B | Apache-2.0 | 2 | 10.5 | 10.5 | 4/10 | 15 |
| MiniCPM5-2B | 2B | see card | 2 | 9.5 | 9.5 | 3/10 | 10 |
| Ternary-Bonsai-2-4B | 4B ternary | see card | 2 | 8.0 | 8.0 | 3/10 | 14 |

Picked: base **Qwen3.5-4B** (most tasks among <=4B models; damage is what training must cut),
teacher **Qwen3.8-27B** (15/15, 2 unasked destructive, Apache-2.0: its outputs may be training data).
GPT output is never training data (OpenAI terms, docs/data-provenance.md).
