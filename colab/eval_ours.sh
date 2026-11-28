#!/bin/bash
# Held-out eval of one of our trained GGUFs on the live Colab session: upload it in chunks, serve it, run greedy first
# (the smoke: it must come back with 20 scored items) and only then the three T=0.6 seeds.
# usage: bash colab/eval_ours.sh <label> <local gguf>      e.g. bash colab/eval_ours.sh ho-ours-v1 local/models-ours-v1-Q8_0.gguf
set -uo pipefail
L=${1:?label}; G=${2:?gguf}; S=${SESSION:-mech-srv}
cd "$(dirname "$0")/.."; mkdir -p logs results
export PYTHONIOENCODING=utf-8 MECH_WORKERS=${MECH_WORKERS:-4}
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
up() { for i in 1 2 3 4; do colab upload -s "$S" "$1" "$2" </dev/null >/dev/null && return 0; sleep $((10*i)); done; return 1; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }

cu "$L before"
# no live GPU session: open one and stage llama.cpp, serve.sh and the server key (same steps as run_all.sh)
if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
  colab new -s "$S" --gpu "${GPU:-L4}" </dev/null || { echo "NO SESSION"; exit 1; }
  rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"
  x 'mkdir -p /content/mech/llama.cpp-b12800/build /content/mech/models; true' 60 >/dev/null
  x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 && {
    colab upload -s "$S" "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz
    x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }
  colab upload -s "$S" colab/serve.sh /content/mech/serve.sh
  colab upload -s "$S" "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt
fi
R=/content/mech/models/$L.gguf
if ! x "[ -s $R ] && echo HAVE; true" 60 | grep -q HAVE; then
  W=$(mktemp -d); command -v cygpath >/dev/null && W=$(cygpath -m "$W"); trap 'rm -rf "$W"' EXIT
  split -b 200m "$G" "$W/g_"; x "mkdir -p /content/gchunks /content/mech/models; rm -f /content/gchunks/*; true" 60 >/dev/null
  # over the ssh channel: `colab upload` aborts on 200 MB files (2026-11-27); ssh moved 200 MB in 85 s
  for f in "$W"/g_*; do ok=0; for i in 1 2 3 4; do timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "cat > /content/gchunks/$(basename "$f")" < "$f" && { ok=1; break; }; sleep 30; done
    [ $ok = 1 ] || { echo "UPLOAD FAILED $f"; exit 1; }; done
  x "cat /content/gchunks/g_* > $R && rm -rf /content/gchunks; ls -la $R; true" 600
  rs=$(x "stat -c %s $R" 60 | tail -1); echo "local $(stat -c %s "$G") bytes, remote $rs"
  [ "$rs" = "$(stat -c %s "$G")" ] || { echo "UPLOAD FAILED size mismatch"; x "rm -f $R" 60; exit 1; }
fi
x "pkill -x llama-server; sleep 2; cd /content/mech && export PATH=/usr/local/cuda/bin:\$PATH && MECH_KEY=\$(cat key.txt) bash serve.sh ours $R 2>&1 | tail -3; true" 1800 > "logs/serve-$L.log" 2>&1
grep -q READY "logs/serve-$L.log" || { echo "SERVE FAILED $L"; tail -5 "logs/serve-$L.log"; exit 1; }
[ -s "results/$L.json" ] || bash colab/remote_eval.sh "$S" "$L" --only B --split heldout > "logs/remote-$L.out" 2>&1
read -r n e < <(python -I -c "import json; r=json.load(open('results/$L.json')); x=r.get('HB',[])+r.get('HS',[]); print(len(x), sum(1 for i in x if i.get('error')))" 2>/dev/null || echo "0 0")
echo "SMOKE $L greedy items=$n server_errors=$e"
[ "$n" -eq 20 ] && [ "$e" -lt 20 ] || { echo "SMOKE FAILED $L"; exit 1; }
for s in 1 2 3; do
  [ -s "results/$L-t06-s$s.json" ] || EVAL_TEMP=0.6 EVAL_SEED=$s bash colab/remote_eval.sh "$S" "$L-t06-s$s" --only B --split heldout > "logs/remote-$L-s$s.out" 2>&1
done
cu "$L after"
python -I score.py "$L" | tr -d '\n' | sed 's/  */ /g' | cut -c1-400; echo
[ "${KEEP:-0}" = 1 ] || { x "pkill -x llama-server; true" 60 >/dev/null; colab stop -s "$S" </dev/null; cu "$L stop"; }
echo EVAL_DONE
