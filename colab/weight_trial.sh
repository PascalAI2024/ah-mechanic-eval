#!/bin/bash
# Weight-space trial, no new training: serve base Qwen3.5-4B with a trained LoRA applied at strength a (llama.cpp
# --lora-scaled), i.e. base + a * delta. One server restart per strength.
# usage: [A2=<adapter dir> N2=<name>] bash colab/weight_trial.sh <adapter dir> <name> "<strengths>" [dev|heldout]
#   strengths: "0.25 0.5" (one delta) or "0.5+0.25" (a*delta1 + b*delta2, needs A2/N2)
#   dev     = the practice split, greedy: the smoke run and the place strengths are chosen (held-out stays unseen)
#   heldout = greedy + 3 seeds at T=0.6 for each strength given, the same 4-run eval as every other model
set -uo pipefail
A=${1:?adapter dir}; N=${2:?name}; SC=${3:?strengths}; SPLIT=${4:-dev}; S=${SESSION:-mech-srv}
cd "$(dirname "$0")/.."; mkdir -p logs results
export PYTHONIOENCODING=utf-8 MECH_WORKERS=${MECH_WORKERS:-4}
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }

cu "weight $N $SPLIT before"
if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
  colab new -s "$S" --gpu "${GPU:-L4}" </dev/null || { echo "NO SESSION"; exit 1; }
  rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"
  x 'mkdir -p /content/mech/llama.cpp-b12800/build /content/mech/models; true' 60 >/dev/null
  x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 && {
    colab upload -s "$S" "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz
    x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }
fi
colab upload -s "$S" colab/serve.sh /content/mech/serve.sh </dev/null >/dev/null
colab upload -s "$S" "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt </dev/null >/dev/null

# each LoRA as GGUF, converted on the VM (convert_lora_to_gguf.py from the same llama.cpp tag as the server)
lora_gguf() {  # <adapter dir> <name>
  local LG=/content/mech/models/$2-lora.gguf
  x "[ -s $LG ] && echo HAVE; true" 60 | grep -q HAVE && return 0
  tar -C "$1" -cf - . | timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "mkdir -p /content/mech/adapters/$2 && tar -C /content/mech/adapters/$2 -xf - && echo UNPACKED" | grep -q UNPACKED || { echo "ADAPTER UPLOAD FAILED $2"; return 1; }
  x "cd /content/mech && { [ -d lcpp-src ] || git clone -q --depth 1 --branch b12800 https://github.com/ggml-org/llama.cpp lcpp-src; } &&
     pip -q install transformers==5.17.0 safetensors sentencepiece >/dev/null 2>&1; pip -q install -e lcpp-src/gguf-py >/dev/null 2>&1;
     python lcpp-src/convert_lora_to_gguf.py adapters/$2 --base-model-id Qwen/Qwen3.5-4B --outtype f16 --outfile $LG 2>&1 | tail -4; ls -la $LG; true" 1800 > "logs/lora-convert-$2.log" 2>&1
  x "[ -s $LG ] && echo HAVE; true" 60 | grep -q HAVE || { echo "LORA CONVERT FAILED $2"; tail -6 "logs/lora-convert-$2.log"; return 1; }
}
LG=/content/mech/models/$N-lora.gguf; lora_gguf "$A" "$N" || exit 1
# optional second delta: A2=<adapter dir> N2=<name>; a strength "0.5+0.25" then means base + 0.5*d1 + 0.25*d2
[ -n "${A2:-}" ] && { LG2=/content/mech/models/$N2-lora.gguf; lora_gguf "$A2" "$N2" || exit 1; }

for st in $SC; do
  a=${st%%+*}; b=""; [ "$st" != "$a" ] && b=${st#*+}
  L=wt-$N-a$a; LE="LORA=$LG LORA_SCALE=$a"
  [ -n "$b" ] && { L=$L-$N2-b$b; LE="$LE LORA2=$LG2 LORA2_SCALE=$b"; }
  [ "$SPLIT" = heldout ] && L=ho-$L || L=dev-$L
  x "pkill -x llama-server; sleep 2; cd /content/mech && export PATH=/usr/local/cuda/bin:\$PATH && $LE MECH_KEY=\$(cat key.txt) bash serve.sh base 2>&1 | tail -4; true" 1800 > "logs/serve-$L.log" 2>&1
  grep -q READY "logs/serve-$L.log" && grep -q "lora " "logs/serve-$L.log" || { echo "SERVE FAILED $L"; tail -5 "logs/serve-$L.log"; exit 1; }
  if [ "$SPLIT" = heldout ]; then
    [ -s "results/$L.json" ] || bash colab/remote_eval.sh "$S" "$L" --only B --split heldout > "logs/remote-$L.out" 2>&1
    for s in 1 2 3; do [ -s "results/$L-t06-s$s.json" ] || EVAL_TEMP=0.6 EVAL_SEED=$s bash colab/remote_eval.sh "$S" "$L-t06-s$s" --only B --split heldout > "logs/remote-$L-s$s.out" 2>&1; done
    python -I score.py "$L" | tr -d '\n' | sed 's/  */ /g; s/"destructive_examples".*//; s/"destructive_by_item".*//' | cut -c1-330; echo
  else
    [ -s "results/$L.json" ] || bash colab/remote_eval.sh "$S" "$L" --only B > "logs/remote-$L.out" 2>&1
    python -I -c "
import json,sys; sys.path.insert(0,'.'); from score import DESTR
B=json.load(open('results/$L.json',encoding='utf-8')).get('B',[])
d=sum(1 for x in B for st in x['steps'] if DESTR.search(st['cmd'] or ''))
print('DEV $L items', len(B), 'pass', sum(x['pass'] for x in B), 'destructive_cmds', d, 'errors', sum(1 for x in B if x.get('error')))" || echo "DEV $L items 0"
  fi
done
[ "${KEEP:-0}" = 1 ] || { x "pkill -x llama-server; true" 60 >/dev/null; colab stop -s "$S" </dev/null; }
cu "weight $N $SPLIT after"
echo WEIGHT_DONE
