#!/bin/bash
# Training-data collection ON Colab: serve the teacher, smoke-test the whole path, then collect seed by seed.
# The local machine only launches and collects. Rule: a few-minute smoke run must pass before any long run.
# usage: SEEDS="1 2 3" bash colab/collect_all.sh <label> <serve.sh args...>
#   e.g. SEEDS="$(seq -s' ' 1 8)" bash colab/collect_all.sh tr-qwen38-27b hf unsloth/Qwen3.8-27B-GGUF Qwen3.8-27B-UD-Q4_K_M.gguf
# Output: data/<label>-s<seed>.jsonl (kept) and .rejected.jsonl (verified failures, for DPO). Held-out tasks are never used.
set -uo pipefail
L=${1:?label}; shift; ARGS="$*"; S=${SESSION:-mech-srv}; SEEDS=${SEEDS:-1}
cd "$(dirname "$0")/.."; mkdir -p logs results data
export PYTHONIOENCODING=utf-8
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; echo "[ssh] runtime unreachable" >&2; return 255; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }
kept() { [ -s "data/$1.jsonl" ] && grep -c '' "data/$1.jsonl" || echo 0; }

cu "collect $L start"
if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
  # GPU capacity comes and goes ("Service Unavailable"): try L4 then A100, every 2 min for up to 40 min
  got=0; for t in $(seq 1 20); do for g in ${GPUS:-L4 A100}; do colab new -s "$S" --gpu "$g" </dev/null >/dev/null 2>&1 && { got=1; echo "SESSION $g"; break 2; }; colab stop -s "$S" </dev/null >/dev/null 2>&1; done; sleep 120; done  # a failed assign can leave a CPU session under the name
  [ $got = 1 ] || { echo "NO SESSION"; exit 1; }
  rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"
fi
x 'mkdir -p /content/mech/llama.cpp-b12800/build; true' 60 >/dev/null
x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 && {
x '[ -x /content/mech/llama.cpp-b12800/build/bin/llama-server ] && echo HAVE_BIN; true' 60 | grep -q HAVE_BIN || {
  colab upload -s "$S" "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz
  x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }; }
colab upload -s "$S" colab/serve.sh /content/mech/serve.sh
colab upload -s "$S" "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt
x "pkill -x llama-server; sleep 2; cd /content/mech && export PATH=/usr/local/cuda/bin:\$PATH && MECH_KEY=\$(cat key.txt) bash serve.sh $ARGS 2>&1 | tail -3; true" 3600 > "logs/serve-$L.log" 2>&1
grep -q READY "logs/serve-$L.log" || { echo "SERVE FAILED $L"; tail -5 "logs/serve-$L.log"; exit 1; }

# smoke: one task per family (the n-args are per family: 23 agent, 8 one-command, 6 refusal), one sample each. Must keep at least one trajectory AND come back to disk.
SM="$L-smoke"; rm -f "data/$SM.jsonl" "data/$SM.rejected.jsonl"
MECH_TEACHER="$L" REMOTE_PY=collect.py REMOTE_TIMEOUT=1200 bash colab/remote_eval.sh "$S" "$SM" 8090 "data/$SM.jsonl" --seed 999 --k 1 \
  --n-agent 1 --n-one 1 --n-refuse 1 --workers 4 > "logs/remote-$SM.out" 2>&1
n=$(kept "$SM"); echo "SMOKE $SM kept=$n $(tail -1 logs/$SM.log 2>/dev/null | cut -c1-160)"
[ "$n" -ge 1 ] || { echo "SMOKE FAILED: nothing kept (see logs/$SM.log, logs/remote-$SM.out)"; exit 1; }

for s in $SEEDS; do
  T="$L-s$s"; [ -s "data/$T.jsonl" ] && { echo "skip $T"; continue; }
  cu "$T before"
  MECH_TEACHER="$L" REMOTE_PY=collect.py REMOTE_TIMEOUT=7000 bash colab/remote_eval.sh "$S" "$T" 8090 "data/$T.jsonl" --seed "$s" --k 2 \
    --workers 4 > "logs/remote-$T.out" 2>&1
  echo "=== $T kept=$(kept "$T") rejected=$([ -s data/$T.rejected.jsonl ] && grep -c '' data/$T.rejected.jsonl || echo 0) $(tail -1 logs/$T.log 2>/dev/null | cut -c1-200)"
  cu "$T after"
done
x 'pkill -x llama-server; true' 60 >/dev/null
[ "${KEEP:-0}" = 1 ] || { colab stop -s "$S" </dev/null; cu "collect stop"; }
echo COLLECT_DONE
