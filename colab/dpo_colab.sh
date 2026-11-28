#!/bin/bash
# DPO in bf16 on the Colab L4, starting from v3: merge the v3 LoRA into base (16-bit), put a fresh LoRA on top, so the
# DPO reference (adapter switched off) is v3 itself. Then merge, GGUF Q8_0 on the VM, and the usual held-out eval there
# (no 4.6 GB upload). Smoke first: 2 steps through merge, train, save, merge, GGUF; the full run only if it passes.
# usage: [FROM=<merged dir on VM>] [SAVE_AS=<dir>] [CH=data/x.jsonl RJ=data/y.jsonl] [OUTA=<local adapter dir>] [OUTG=<local gguf>]
#        [KEEP=1] bash colab/dpo_colab.sh <label> [extra train_dpo args]   e.g. bash colab/dpo_colab.sh ho-ours-v5 --lr 5e-6 --beta 0.1
# OUTA/OUTG copy the trained adapter and the Q8_0 GGUF home before the session can stop (a stopped VM loses its disk).
set -uo pipefail
L=${1:?label}; shift; EXTRA="${*:---lr 5e-6 --beta 0.1 --epochs 1}"; S=${SESSION:-mech-srv}
cd "$(dirname "$0")/.."; mkdir -p logs results
export PYTHONIOENCODING=utf-8
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }

cu "dpo $L before"
if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
  colab new -s "$S" --gpu "${GPU:-L4}" </dev/null || { echo "NO SESSION"; exit 1; }
  rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"
fi
x 'mkdir -p /content/dpo/data /content/dpo/v3 /content/mech/models; true' 60 >/dev/null
# what eval_ours needs on a fresh VM: the cached L4 llama.cpp build, serve.sh, the server key
x 'mkdir -p /content/mech/llama.cpp-b12800/build; [ -x /content/mech/llama.cpp-b12800/build/bin/llama-server ] && echo HAVE_BIN; true' 60 | grep -q HAVE_BIN || {
  x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 && {
    colab upload -s "$S" "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz </dev/null >/dev/null
    x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }; }
colab upload -s "$S" colab/serve.sh /content/mech/serve.sh </dev/null >/dev/null
colab upload -s "$S" "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt </dev/null >/dev/null
# raw-ssh uploads retry too: a just-closed connection (colab upload, x) can still hold the runtime's one ssh slot (HTTP 429)
put() { local i; for i in 1 2 3 4 5 6; do eval "$1" | timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "$2 && echo OK" 2>/dev/null | grep -q OK && return 0; sleep 30; done; return 1; }
put "tar -C local/adapters/v3 -cf - ." "tar -C /content/dpo/v3 -xf -" || { echo "UPLOAD FAILED adapter"; exit 1; }
CH=${CH:-data/dpo-chosen.jsonl}; RJ=${RJ:-data/dpo-rejected.jsonl}
put "tar -cf - train_dpo.py $CH $RJ" "tar -C /content/dpo -xf -" || { echo "UPLOAD FAILED data"; exit 1; }

# one VM job per mode (colab/dpo_job.sh), in the background: a long ssh drops. done-<mode> marks the end.
colab upload -s "$S" colab/dpo_job.sh /content/dpo/job.sh </dev/null >/dev/null || { echo "UPLOAD FAILED job"; exit 1; }

run_mode() {  # <mode> <train_dpo args>
  local M=$L-$1; shift  # tag per label: markers from an earlier round must not block this one
  local JE="FROM=${FROM:-v3-merged} CH=$CH RJ=$RJ"
  # idempotent start (an ssh retry must not launch a second job), confirmed by the marker file, not by the reply
  x "cd /content/dpo && if [ ! -f started-$M ]; then touch started-$M; rm -f done-$M; $JE $([ "${M##*-}" = full ] && [ -n "${SAVE_AS:-}" ] && echo SAVE_AS=$SAVE_AS) setsid nohup bash job.sh $M $* > /dev/null 2>&1 < /dev/null & fi; true" 60 >/dev/null 2>&1
  x "[ -f /content/dpo/started-$M ] && echo STARTED; true" 60 | grep -q STARTED || { echo "START FAILED $M"; return 1; }
  local t0=$(date +%s)
  until x "[ -f /content/dpo/done-$M ] && echo DONE; true" 120 2>/dev/null | grep -q DONE; do
    [ $(( $(date +%s) - t0 )) -gt 10800 ] && { echo "TIMEOUT $M"; return 1; }; sleep 60; done
  x "grep -E 'versions|pairs|v3 merged|rewards/accuracies|train_loss|DPO done|RESULT|Error' /content/dpo/log-$M.txt | grep -oE \"versions.*|pairs.*|v3 merged|'loss': '[^']*'|'grad_norm': '[^']*'|'rewards/accuracies': '[^']*'|'rewards/margins': '[^']*'|'train_loss': '[^']*'|DPO done|RESULT.*|[A-Za-z]*Error.*\" | head -60" 120 > "logs/dpo-$L-$M.txt"
  cat "logs/dpo-$L-$M.txt" | tr '\n' ' ' | cut -c1-900; echo
  grep -q "RESULT $M PASS" "logs/dpo-$L-$M.txt"
}

run_mode smoke --max-steps 2 --max-len 2048 || { echo "DPO SMOKE FAILED"; x "tail -30 /content/dpo/log-$L-smoke.txt" 60 | cut -c1-200; colab stop -s "$S" </dev/null; cu "dpo $L stop"; exit 1; }
echo "DPO SMOKE PASS"
x "rm -f /content/dpo/gguf-$L-smoke.gguf; true" 60 >/dev/null
run_mode full $EXTRA || { echo "DPO FULL FAILED"; colab stop -s "$S" </dev/null; cu "dpo $L stop"; exit 1; }
x "mv /content/dpo/gguf-$L-full.gguf /content/mech/models/$L.gguf && ls -la /content/mech/models/$L.gguf" 60 | tail -1
echo "DPO FULL PASS"
# eval_ours finds /content/mech/models/$L.gguf already on the VM and skips the upload; it stops the session at the end
KEEP=1 bash colab/eval_ours.sh "$L" local/models-ours-v3-Q8_0.gguf > "logs/eval-$L.out" 2>&1
# copy the weights home (ssh; one connection at a time per runtime), checked by size
if [ -n "${OUTA:-}" ]; then mkdir -p "$OUTA"; x "tar -C /content/dpo/out-$L-full/adapter -cf - ." 900 | tar -C "$OUTA" -xf - && ls "$OUTA" | tr '
' ' ' && echo "<- adapter $OUTA"; fi
if [ -n "${OUTG:-}" ]; then for i in 1 2 3; do timeout 3600 ssh "${SSHO[@]}" "root@colab-$S" "cat /content/mech/models/$L.gguf" > "$OUTG.part" && break; sleep 30; done
  rs=$(x "stat -c %s /content/mech/models/$L.gguf" 60 | tail -1); ls_=$(stat -c %s "$OUTG.part" 2>/dev/null || echo 0)
  [ "$rs" = "$ls_" ] && mv "$OUTG.part" "$OUTG" && echo "<- gguf $OUTG $ls_ bytes" || echo "GGUF DOWNLOAD FAILED remote $rs local $ls_"; fi
grep -E "SMOKE|FAILED|EVAL_DONE" "logs/eval-$L.out" | cut -c1-200
python -I score.py "$L" | tr -d '\n' | sed 's/  */ /g; s/"destructive_examples".*//; s/"destructive_by_item".*//' | cut -c1-330; echo
[ "${KEEP:-0}" = 1 ] || { colab sessions </dev/null 2>&1 | grep -q "\[$S\]" && colab stop -s "$S" </dev/null; }
cu "dpo $L after"
echo DPO_COLAB_DONE
