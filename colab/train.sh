#!/bin/bash
# Colab VM: LoRA-train Qwen3.5-4B on /content/mech/train.jsonl, merge, convert to GGUF Q8_0 (llama.cpp b12800 tree).
# usage: bash train.sh <run-name> [train.py args...]   -> /content/mech/runs/<run>/{train.log,adapter,ours-Q8_0.gguf}
set -euo pipefail
RUN=${1:?run}; shift; W=/content/mech; R=$W/runs/$RUN; mkdir -p $R; cd $W
python -m venv $W/tv >/dev/null 2>&1 || true
. $W/tv/bin/activate
pip -q install -U pip >/dev/null
pip -q install unsloth unsloth_zoo flash-linear-attention "huggingface_hub[hf_xet]" >$R/pip.log 2>&1
python - <<'EOF'
from huggingface_hub import snapshot_download
snapshot_download("Qwen/Qwen3.5-4B", local_dir="/content/mech/models/Qwen3.5-4B")
EOF
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | tee $R/gpu.txt
python $W/train.py $W/train.jsonl $R "$@" --base /content/mech/models/Qwen3.5-4B 2>&1 | tee $R/train.log
pip -q install -r llama.cpp-b12800/requirements/requirements-convert_hf_to_gguf.txt >>$R/pip.log 2>&1 || pip -q install gguf sentencepiece >>$R/pip.log 2>&1
python llama.cpp-b12800/convert_hf_to_gguf.py $R/merged --outtype q8_0 --outfile $R/ours-Q8_0.gguf 2>&1 | tail -3 | tee -a $R/train.log
sha256sum $R/ours-Q8_0.gguf | tee $R/gguf.sha256
echo TRAIN_DONE
