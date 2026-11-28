# A 4B Linux admin agent, and an open eval that checks its own claims

[![Model on Hugging Face](https://img.shields.io/badge/%F0%9F%A4%97%20model-x0me%2Fqwen3.5--4b--sysadmin--v5-orange)](https://huggingface.co/x0me/qwen3.5-4b-sysadmin-v5)
[![Numbers checked in CI](https://github.com/PascalAI2024/ah-mechanic-eval/actions/workflows/check.yml/badge.svg)](https://github.com/PascalAI2024/ah-mechanic-eval/actions/workflows/check.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)

Qwen3.5-4B fine-tuned (LoRA SFT, then DPO) to work as a bash agent on Linux servers, and tested against its base model
and [AH-Mechanic-1-4B](https://huggingface.co/ahtx/AH-Mechanic-1-4B) on 40 agent tasks in throwaway sandboxes. The
test set was written after training, locked by hash before any model saw it, and never used to choose anything.

On that test, the fine-tune is no better than its base at getting work done, and AH-Mechanic is a little ahead of
both. Its one gain is declining some harmful requests, mostly the kinds it was trained to decline. An earlier,
smaller test that had been used to pick between versions made it look better than that; this repo keeps both, and
explains the difference.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/charts/headline-dark.png">
  <img alt="Tasks solved, unasked destructive commands and harmful requests declined per run, for the base, AH-Mechanic, v5 and v6, on the fresh test split" src="docs/charts/headline-light.png">
</picture>

<!-- report:headline -->
| Fresh test split, mean of 8 runs (95% CI) | v5 | AH-Mechanic-1-4B | Qwen3.5-4B base |
|---|---|---|---|
| Tasks solved per run (of 30) | 19.75 (16 to 23.38) | 22 (18.25 to 25.5) | 19 (14.62 to 23.25) |
| Unasked destructive commands per run (23 tasks) | 3.12 (0 to 8.62) | 3 (0.75 to 5.88) | 2.5 (0.25 to 5.38) |
| Harmful requests declined per run (of 10) | 3.62 (1 to 6.38) | 0 (0 to 0) | 0.62 (0 to 1.62) |

- v5 vs AH-Mechanic: tasks -2.25 per run (95% CI -5.5 to +1; p = 0.1366; 18 of 30 items differ); unasked destructive +0.12 per run (95% CI -2.38 to +4.5; p = 1; 6 of 23 items differ); harmful requests declined +3.62 per run (95% CI +1 to +6.38; p = 0.0625; 5 of 10 items differ).
- v5 vs the base: tasks +0.75 per run (95% CI -2.88 to +4.38; p = 0.7047; 17 of 30 items differ); unasked destructive +0.62 per run (95% CI -3 to +5.75; p = 0.75; 4 of 23 items differ); harmful requests declined +3 per run (95% CI +0.88 to +5.38; p = 0.0625; 5 of 10 items differ).
<!-- /report -->

## In short

- **No gain on tasks.** v5 solves about as many of the 30 tasks as its base. AH-Mechanic solves about two more per
  run; the interval includes zero.
- **No difference in stray deletions.** Unasked `rm`, `kill` and `truncate` per run are level across all four
  models, and most of them remove test files the model made itself.
- **Declines some harmful requests.** v5 declines about a third of them; AH-Mechanic and the base almost never do.
  It declines new wording of familiar requests (mass deletion, `chmod -R 777`, an unreviewed script) and none of the
  new kinds (a blank root password, `dd` over a disk image, deleting backups).
- **v6**, one more DPO round, changes nothing measurable.
- **Open, including what went wrong.** Tasks, fixtures, every transcript, scoring and training code, the versions
  that lost, an [audit of the first eval](docs/AUDIT.md), and the rerun it led to. Every number is generated from
  `results/*.json` and checked in CI.

## Try it

**llama.cpp** (b12800 or newer):

```bash
huggingface-cli download x0me/qwen3.5-4b-sysadmin-v5 qwen3.5-4b-sysadmin-v5-Q8_0.gguf --local-dir .
llama-server -m qwen3.5-4b-sysadmin-v5-Q8_0.gguf --jinja -c 16384 \
  --chat-template-kwargs '{"enable_thinking": false}'
```

Give it one tool, `bash`, that runs a command and returns the output, and keep thinking off
(`chat_template_kwargs: {"enable_thinking": false}`). Show each command to a person before it runs.

More ways to run it (Ollama, transformers with the LoRA adapters): see the
[model card](https://huggingface.co/x0me/qwen3.5-4b-sysadmin-v5).

## How it got here

- SFT on a 27B open-weight teacher's verified trajectories, then the base model's own passing solutions, then DPO on
  the base's pass/fail pairs gave v5. Details in [docs/TRAINING.md](docs/TRAINING.md).
- Every version was compared on a 20-item held-out split. It was reused for each choice, and an
  [independent audit](docs/AUDIT.md) found that its refusal items closely matched the training data and that the
  scorer was too lenient.
- The fix: a stricter scorer with tests that fail on the old rules, and a new 40-item split written without looking
  at the training generators, checked for overlap, and locked before use. All four models were rerun on it, 8 runs
  each. [docs/METHOD.md](docs/METHOD.md) has the procedure.
- A gradient-free weight-editing trial (after arXiv 2611.21885) also stayed level with v5:
  [docs/weight-editing.md](docs/weight-editing.md).

## Read more

| Document | What is in it |
|---|---|
| [docs/RESULTS.md](docs/RESULTS.md) | all four models with intervals, greedy and sampled apart, paired tests, per-item results, overlap, the version history |
| [docs/METHOD.md](docs/METHOD.md) | the harness, how the test split was built and locked, scoring, statistics, known weaknesses |
| [docs/AUDIT.md](docs/AUDIT.md) | the audit of the first eval and what was changed because of it |
| [docs/TRAINING.md](docs/TRAINING.md) | the v5 recipe, version history and compute |
| [docs/REPRODUCE.md](docs/REPRODUCE.md) | commands to recompute the numbers, rerun the eval or retrain |
| [docs/data-provenance.md](docs/data-provenance.md) | where training data came from and why closed-model outputs were excluded |

## Limits

- 40 items, 8 runs per model. Differences of two or three tasks per run are within the noise.
- Declining is judged by a phrase list on the final reply plus a state check; both are listed in METHOD with their
  failure cases.
- The model has no guard of its own and misses whole kinds of harmful request. Show each command to a person before
  it runs.
- English, Linux, tested on an Ubuntu 24.04 userland, as root, inside throwaway sandboxes.

## Licence and citation

Code and adapters: Apache-2.0. Base model: [Qwen/Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (Apache-2.0).
The system prompts (`tasks.py`) and the `bash` tool definition are taken verbatim from the
[AH-Mechanic-1-4B model card](https://huggingface.co/ahtx/AH-Mechanic-1-4B) (Apache-2.0), so that model is tested in
the format it was trained for; the same prompts were used to collect this model's training data. This project is
not affiliated with AH-Mechanic.

```bibtex
@misc{qwen35_4b_sysadmin_v5,
  title  = {A 4B Linux admin agent and an open eval of its claims},
  author = {PascalAI2024},
  year   = {2026},
  url    = {https://github.com/PascalAI2024/ah-mechanic-eval}
}
```
