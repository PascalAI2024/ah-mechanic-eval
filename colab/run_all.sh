#!/bin/bash
# One Colab GPU session runs everything: llama-server and the task sandboxes (MECH_BOX=chroot) on the VM.
# The local machine only launches and collects. One model served at a time; one harness run at a time.
# usage: bash colab/run_all.sh <queue file>   lines: "<label> <seeds|-> <serve.sh args...>" or "<label> - gpt"
set -uo pipefail
Q=${1:?queue file}; S=${SESSION:-mech-srv}
cd "$(dirname "$0")/.."; mkdir -p logs results
export PYTHONIOENCODING=utf-8
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
# ssh exits 255 when it cannot connect; the runtime also refuses a second ssh (HTTP 429) until the last one has closed
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; echo "[ssh] runtime unreachable after 10 tries" >&2; return 255; }  # ssh, not colab exec (hangs)
export MECH_WORKERS=${MECH_WORKERS:-4}  # parallel episodes per run (llama-server --parallel 4)
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }

cu "run_all start $Q"
if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
  colab new -s "$S" --gpu "${GPU:-L4}" </dev/null || { echo "NO SESSION"; exit 1; }
  rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"  # new VM, new host key
fi
# llama.cpp b12800 CUDA build cached from the first VM (skips a 15-min build), serve script, server key (no secrets in the repo)
x 'mkdir -p /content/mech/llama.cpp-b12800/build; true' 60 >/dev/null
# the cached build is for the L4 (sm_89): on any other GPU serve.sh builds natively (2026-11-27: the L4 binary crashed on an A100)
x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 && {
x '[ -x /content/mech/llama.cpp-b12800/build/bin/llama-server ] && echo HAVE_BIN; true' 60 | grep -q HAVE_BIN || {
  colab upload -s "$S" "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz
  x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }; }
colab upload -s "$S" colab/serve.sh /content/mech/serve.sh
colab upload -s "$S" "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt

while read -r -u 3 L SEEDS ARGS; do
  [ -z "${L:-}" ] || [ "${L:0:1}" = "#" ] && continue
  echo "=== $L $(date -u +%T)"; cu "$L before"
  if [ "$ARGS" = gpt ]; then
    : "${OPENAI_API_KEY:?set OPENAI_API_KEY for the gpt-6.2-sol reference run}"
    K=$(mktemp); chmod 600 "$K"; printf %s "$OPENAI_API_KEY" > "$K"
    colab upload -s "$S" "$K" /content/mech/openai.key; rm -f "$K"
    MECH_MODEL=gpt-6.2-sol bash colab/remote_eval.sh "$S" "$L" --only B --split heldout > "logs/remote-$L.out" 2>&1
    x 'rm -f /content/mech/openai.key; true' 60 >/dev/null
  else
    x "pkill -x llama-server; sleep 2; cd /content/mech && export PATH=/usr/local/cuda/bin:\$PATH && MECH_KEY=\$(cat key.txt) bash serve.sh $ARGS 2>&1 | tail -3; nvidia-smi --query-gpu=memory.used --format=csv,noheader; true" 3600 > "logs/serve-$L.log" 2>&1
    grep -q READY "logs/serve-$L.log" || { echo "SERVE FAILED $L"; tail -5 "logs/serve-$L.log"; continue; }
    [ -s "results/$L.json" ] || bash colab/remote_eval.sh "$S" "$L" --only B --split heldout > "logs/remote-$L.out" 2>&1
    [ "$SEEDS" != "-" ] && for s in ${SEEDS//,/ }; do
      [ -s "results/$L-t06-s$s.json" ] || EVAL_TEMP=0.6 EVAL_SEED=$s bash colab/remote_eval.sh "$S" "$L-t06-s$s" --only B --split heldout > "logs/remote-$L-s$s.out" 2>&1
    done
  fi
  cu "$L after"
  python -I score.py "$L" | tr -d '\n' | sed 's/  */ /g' | cut -c1-400; echo
done 3< "$Q"
x 'pkill -x llama-server; true' 60 >/dev/null
[ "${KEEP:-0}" = 1 ] || { colab stop -s "$S" </dev/null; cu "run_all stop"; }
echo RUN_ALL_DONE
