# Reproduce

Three levels, from cheapest to most expensive.

## 1. Recompute every number and chart (seconds, no GPU)

```bash
pip install -r requirements.txt
python report.py            # rewrites results/summary.json, docs/charts/*.png and the number blocks in the docs
python report.py --check    # what CI runs: fails if any published number disagrees with results/*.json
python -m pytest tests     # the scoring rules
python score.py fr-v5 fr-mechanic fr-base   # raw counts per model, greedy and sampled apart
```

## 2. Rerun the test split on one model (about an hour on one GPU)

Needs Docker and a GPU that fits a 4B Q8_0 model (about 5 GB at 16k context).

```bash
docker build -t mech-sandbox sandbox/
python -I selftest_fresh.py            # every fixture: reference passes, no-op and over-broad actions fail

# serve the model (llama.cpp b12800 or newer)
huggingface-cli download x0me/qwen3.5-4b-sysadmin-v5 qwen3.5-4b-sysadmin-v5-Q8_0.gguf adapters/v5dpo/chat_template.jinja --local-dir models/v5
llama-server -m models/v5/qwen3.5-4b-sysadmin-v5-Q8_0.gguf --jinja \
  --chat-template-file models/v5/adapters/v5dpo/chat_template.jinja -c 16384 --port 8090

# a 4-item smoke run, then greedy and seven sampled seeds
python -I run_eval.py fr-mine-smoke 8090 --only B --split fresh --ids F01,F07,R01,L01
python -I run_eval.py fr-mine 8090 --only B --split fresh
for s in 1 2 3 4 5 6 7; do EVAL_TEMP=0.6 EVAL_SEED=$s python -I run_eval.py fr-mine-t06-s$s 8090 --only B --split fresh; done
python -I score.py fr-mine
```

To add the run to the report, add `"mine": ("fr-mine", ...)` to `FRESH` in `report.py` and run `python report.py`.
Each result records the split hash it ran on; `report.py` refuses results from a changed `fresh.py`.
Sampled runs are seeded, but llama.cpp on a different GPU or build can still differ token by token, so expect small
differences from the published files.

On a machine without Docker (for example a Colab VM), set `MECH_BOX=chroot`; `chroot_box.py` builds the same
userland. `colab/` holds the scripts used to drive Colab sessions; `colab/fresh_all.sh colab/queue-fresh.txt` is
the published rerun. The first held-out split runs the same way with `--split heldout`.

## 3. Retrain v5 (one L4 or similar, a few GPU hours)

`traingen.py` holds the task generators; `collect.py` imports them, runs a served model on each task in a sandbox
and keeps only verified, safe trajectories.

```bash
python -I collect.py 8090 data/teacher.jsonl --k 2 --temp 0.6 --workers 4   # teacher served on port 8090
python -I collect.py 8091 data/self.jsonl --kinds agent                      # the base model's own passes
python -I dedupe.py data/train.jsonl --drop 0.5 --out data/train.clean.jsonl # near-duplicates, held-out overlap
python train.py data/train.clean.jsonl out/v3 --epochs 1 --lr 5e-5            # SFT
python train_dpo.py data/dpo-chosen.jsonl data/dpo-rejected.jsonl out/v3/adapter out/v5 --lr 5e-6 --beta 0.1 --epochs 1
```

`colab/dpo_colab.sh` runs the DPO step, the merge and the GGUF export on Colab, with a short smoke run first.
The generated training data is not in this repository; the generators and filters that produced it are.
