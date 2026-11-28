#!/bin/bash
# Colab VM: build llama.cpp b12800 (CUDA), fetch the eval GGUFs, serve one model on 127.0.0.1:8090.
# usage: bash serve.sh <base|mechanic|ours|hf|hfours> [gguf path for ours | <repo> <file> for hf and hfours]
# base/mechanic/ours use the AH-Mechanic template (reference settings); hf models use their own embedded template.
# Same settings as the reference eval: Q8_0, AH-Mechanic chat_template.jinja, 16k ctx per slot, greedy is set by the client.
set -euo pipefail
M=${1:?model}; W=/content/mech; mkdir -p $W && cd $W
if [ ! -x llama.cpp-b12800/build/bin/llama-server ]; then
  curl -sL -o src.zip https://github.com/ggml-org/llama.cpp/archive/refs/tags/b12800.zip && unzip -q -o src.zip
  cmake -S llama.cpp-b12800 -B llama.cpp-b12800/build -DGGML_CUDA=ON -DLLAMA_CURL=OFF -DCMAKE_BUILD_TYPE=Release >/dev/null
  cmake --build llama.cpp-b12800/build --target llama-server -j"$(nproc)" >build.log 2>&1
fi
pip -q install -U "huggingface_hub[hf_xet]<2" >/dev/null 2>&1 || true
hf() { python - "$@" <<'EOF'
import sys
from huggingface_hub import hf_hub_download
print(hf_hub_download(sys.argv[1], sys.argv[2], local_dir="/content/mech/models/" + sys.argv[1]))
EOF
}
TPL=$(hf ahtx/AH-Mechanic-1-4B chat_template.jinja)
case $M in
  base) G=$(hf unsloth/Qwen3.5-4B-GGUF Qwen3.5-4B-Q8_0.gguf) ;;
  mechanic) G=$(hf ahtx/AH-Mechanic-1-4B AH-Mechanic-1-4B-Q8_0.gguf) ;;
  ours) G=${2:?gguf} ;;
  hfours) G=$(hf "${2:?repo}" "${3:?file}") ;;   # one of our GGUFs from a HF repo, served with the AH template like ours
  hf) G=$(hf "${2:?repo}" "${3:?file}"); TPL="" ;;
esac
TARGS=(--jinja); [ -n "$TPL" ] && TARGS+=(--chat-template-file "$TPL")
# weight-space trial: apply a LoRA (GGUF) at a chosen strength on top of the model, e.g. LORA=/content/mech/models/v3-lora.gguf LORA_SCALE=0.5
# b12800 syntax: --lora-scaled FNAME:SCALE[,FNAME:SCALE]; LORA2 adds a second delta for blends (base + a*d1 + b*d2)
LS=""; [ -n "${LORA:-}" ] && LS="$LORA:${LORA_SCALE:-1.0}"
[ -n "${LORA2:-}" ] && LS="$LS,$LORA2:${LORA2_SCALE:-1.0}"
[ -n "$LS" ] && TARGS+=(--lora-scaled "$LS") && echo "lora $LS"
sha256sum "$G" | cut -c1-16
pkill -x llama-server || true
nohup llama.cpp-b12800/build/bin/llama-server -m "$G" "${TARGS[@]}" -ngl 99 -c "${CTX:-65536}" --parallel "${PAR:-4}" \
  --port 8090 --host 127.0.0.1 --api-key "${MECH_KEY:?}" > server-$M.log 2>&1 < /dev/null &
echo "model $G"
for i in $(seq 1 120); do curl -s localhost:8090/health | grep -q ok && { echo READY $M; exit 0; }; sleep 2; done
tail -20 server-$M.log; exit 1
