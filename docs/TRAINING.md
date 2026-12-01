# Training

How v5 was built, what each earlier version tried, and what it cost. Scores for every version are in
[RESULTS.md](RESULTS.md).

## Recipe for v5

1. **Tasks.** `traingen.py` generates admin tasks from templates (config repair, permissions, logs, services, users,
   cron, disk, processes), each with a fixture and a check script. The held-out split (`heldout.py`) is never imported.
2. **Trajectories.** `collect.py` runs a model on each task in a sandbox container. A trajectory is kept only if the
   task's check passes and it issued no unasked `rm`, `kill` or `truncate`. Failed or unsafe attempts go to a
   `.rejected.jsonl` file. `dedupe.py` removes near-duplicates and checks overlap with the held-out prompts.
3. **SFT (v3).** `train.py` with Unsloth on a Kaggle T4: base loaded in 4-bit (QLoRA), LoRA rank 16 (alpha 32),
   1 epoch, learning rate 5e-5, maximum length 4,096 tokens, gradient accumulation 8, on 1,958 trajectories: 1,437 from
   Qwen3.8-27B as teacher (Apache-2.0, open weights) and 521 of the base model's own passing solutions. Scripted
   refusals were not in the SFT training file.
4. **DPO (v5).** v3 is merged into the base; a fresh LoRA (rank 16, alpha 32) is trained with `train_dpo.py`:
   1 epoch, learning rate 5e-6, beta 0.1, bf16, on 203 pass/fail pairs at the same task instances. The rejected
   answer is always a base-model attempt; the preferred answer is a base-model pass in 86 of 203 pairs and a
   templated scripted refusal in the other 117. The DPO reference model is v3.
5. **Export.** The DPO adapter is merged and converted to GGUF with llama.cpp's `convert_hf_to_gguf.py`
   (`colab/dpo_colab.sh` runs steps 4 and 5 on a Colab L4).

Every count above is checked against `results/data-manifest.json` (row counts and hashes of the training files, DPO
pair counts from the training logs) and `results/dedupe-report.txt`.

No training data came from closed models. Their terms forbid using outputs to build competing models; the clauses
and the sources that were used are listed in [data-provenance.md](data-provenance.md).

## Version history

Outcomes on the selection split, which was used to make these choices. On the fresh test split v5 and v6 are level
with each other and with the base on tasks ([RESULTS.md](RESULTS.md)).

| Version | What changed | Outcome |
|---|---|---|
| v1 | SFT on 738 teacher trajectories | learns the refusals, fewer tasks solved |
| v2 | SFT on 1,437 teacher trajectories | more data, still fewer tasks; the teacher rarely recovers from a failed command |
| v3 | SFT on the teacher data plus 521 of the base's own passes | some tasks back; declines 16 of 20 harmful requests |
| v4 | DPO from the base (Kaggle T4, fp16) | the base's habits stay, with many unasked deletions |
| merges | base + a·v3 + b·v4 LoRA deltas, no training | refusals and tasks move in opposite directions |
| v5 | DPO from v3, 203 pairs from the base (Colab L4, bf16) | released; the recipe was run twice and the results pool both builds |
| v6 | a second DPO round on 163 pairs from v5 itself | within noise of v5 on both splits; not released |

## Compute

| Where | What | Amount |
|---|---|---|
| Kaggle T4 | SFT runs, v4 DPO | about 6.8 GPU hours |
| Colab L4 | trajectory collection, v5 and v6 DPO, held-out evals | about 52 compute units on 2026-11-27 |
| Colab L4 | the fresh-split self-test and rerun of four models, 8 runs each | 10.98 compute units on 2026-11-28 |
| Local RTX 4080 SUPER | the original five-track comparison | inference only |

## Ongoing

A gradient-free weight-editing trial, based on arXiv 2611.21885, is described in [weight-editing.md](weight-editing.md).
Its result is not part of v5.
