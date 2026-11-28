#!/bin/bash
# VM side of dpo_colab.sh: [FROM=<merged dir>] [SAVE_AS=<dir>] [CH=.. RJ=..] bash job.sh <tag> <train_dpo args>.
# Writes log-<tag>.txt, gguf-<tag>.gguf, done-<tag>; SAVE_AS keeps the merged result (the start point of a next round).
set -u; M=$1; shift; cd /content/dpo
FROM=${FROM:-v3-merged}; CH=${CH:-data/dpo-chosen.jsonl}; RJ=${RJ:-data/dpo-rejected.jsonl}; SAVE_AS=${SAVE_AS:-}
exec > log-$M.txt 2>&1
pip -q install unsloth==2026.11.12 unsloth_zoo==2026.11.12 transformers==5.17.0 trl==1.15.0 peft==0.22.0 gguf 2>&1 | tail -2
python -c "import torch, transformers, trl; print(\"versions\", torch.__version__, transformers.__version__, trl.__version__, \"bf16\", torch.cuda.is_bf16_supported())"
[ -d lcpp ] || git clone -q --depth 1 --branch b12800 https://github.com/ggml-org/llama.cpp lcpp
if [ ! -f v3-merged/config.json ]; then python - <<EOF
from unsloth import FastModel
m, t = FastModel.from_pretrained("v3", max_seq_length=4096, load_in_4bit=False, load_in_16bit=True, dtype=None)
m.save_pretrained_merged("v3-merged", getattr(t, "tokenizer", t), save_method="merged_16bit")
print("v3 merged")
EOF
fi
rm -rf out-$M
echo "from $FROM data $CH $RJ"
python train_dpo.py $CH $RJ $FROM out-$M "$@" 2>&1 | grep -vE "it/s\]|s/it\]"
python lcpp/convert_hf_to_gguf.py out-$M/merged --outtype q8_0 --outfile gguf-$M.gguf 2>&1 | tail -2
ok=0; [ -f out-$M/adapter/adapter_config.json ] && [ $(stat -c %s gguf-$M.gguf 2>/dev/null || echo 0) -gt 1000000000 ] && ok=1
if [ $ok = 1 ] && [ -n "$SAVE_AS" ]; then rm -rf "$SAVE_AS"; mv out-$M/merged "$SAVE_AS"; echo "saved $SAVE_AS"; else rm -rf out-$M/merged; fi
echo "RESULT $M $([ $ok = 1 ] && echo PASS || echo FAIL)"; touch done-$M
