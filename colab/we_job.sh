#!/bin/bash
# VM side of colab/weight_edit.sh (runs in /content/we, detached): installs the training stack, rebuilds v5 merged
# (base -> v3 merged -> v5dpo merged, the same steps that made v5) and its Q8_0 GGUF, then runs weight_edit.py.
# usage: bash we_job.sh [--smoke]       writes job.log, <smoke|run>/status.txt, and done<flag> at the end
set -u; cd /content/we; F=${1:-}
exec >> "job$F.log" 2>&1
export MECH_BOX=chroot PYTHONIOENCODING=utf-8 MECH_KEY=$(cat /content/mech/key.txt)
echo "== $(date -u +%T) job $F"
python3 -c "import unsloth" 2>/dev/null || pip -q install unsloth==2026.11.12 unsloth_zoo==2026.11.12 transformers==5.17.0 trl==1.15.0 peft==0.22.0 gguf 2>&1 | tail -2
[ -d lcpp ] || git clone -q --depth 1 --branch b12800 https://github.com/ggml-org/llama.cpp lcpp
if [ ! -f v3-merged/config.json ]; then python3 - <<'EOF'
from unsloth import FastModel
m, t = FastModel.from_pretrained("v3", max_seq_length=4096, load_in_4bit=False, load_in_16bit=True, dtype=None)
m.save_pretrained_merged("v3-merged", getattr(t, "tokenizer", t), save_method="merged_16bit")
print("v3 merged")
EOF
fi
if [ ! -f v5-merged/config.json ]; then python3 - <<'EOF'
from unsloth import FastModel
m, t = FastModel.from_pretrained("v5dpo", max_seq_length=4096, load_in_4bit=False, load_in_16bit=True, dtype=None)
m.save_pretrained_merged("v5-merged", getattr(t, "tokenizer", t), save_method="merged_16bit")
print("v5 merged")
EOF
fi
[ -s v5.gguf ] || python3 lcpp/convert_hf_to_gguf.py v5-merged --outtype q8_0 --outfile v5.gguf 2>&1 | tail -2
echo "v5.gguf $(stat -c %s v5.gguf) bytes sha256 $(sha256sum v5.gguf | cut -c1-16)"
python3 weight_edit.py $F; echo "rc $?"
touch "done$F"
