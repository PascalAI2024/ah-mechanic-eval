#!/bin/bash
# Weight-editing trial (docs/weight-editing.md) on Colab. This PC only stages, launches, waits and collects; the whole
# trial runs detached on the VM (colab/we_job.sh -> weight_edit.py), so a dropped ssh loses nothing.
# usage: bash colab/weight_edit.sh start   smoke|full    open/stage the session, start the VM job
#        bash colab/weight_edit.sh wait    smoke|full [minutes]   return when the job ends or after <minutes> (default 55)
#        bash colab/weight_edit.sh collect smoke|full    copy results home, then stop the session (KEEP=1 keeps it)
set -uo pipefail
CMD=${1:?start|wait|collect}; MODE=${2:?smoke|full}; S=${SESSION:-mech-srv}
F=""; D=run; [ "$MODE" = smoke ] && { F=--smoke; D=smoke; }
cd "$(dirname "$0")/.."; mkdir -p logs/we results
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
up() { for i in 1 2 3 4; do colab upload -s "$S" "$1" "$2" </dev/null >/dev/null && return 0; sleep $((10*i)); done; return 1; }
put() { local i; for i in 1 2 3 4 5 6; do eval "$1" | timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "$2 && echo OK" 2>/dev/null | grep -q OK && return 0; sleep 30; done; return 1; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }

if [ "$CMD" = start ]; then
  cu "we $MODE before"
  if ! x 'nvidia-smi -L >/dev/null 2>&1 && echo GPU_OK; true' 60 2>/dev/null | grep -q GPU_OK; then
    got=0; for t in $(seq 1 20); do for g in ${GPUS:-L4}; do colab new -s "$S" --gpu "$g" </dev/null >/dev/null 2>&1 && { got=1; echo "SESSION $g"; break 2; }; colab stop -s "$S" </dev/null >/dev/null 2>&1; done; sleep 120; done
    [ $got = 1 ] || { echo "NO SESSION"; exit 1; }
    rm -f "${COLAB_KNOWN_HOSTS:-local/colab-known_hosts}"
  fi
  x 'mkdir -p /content/mech/llama.cpp-b12800/build /content/mech/models /content/mech/harness /content/we; true' 60 >/dev/null
  x '[ -x /content/mech/llama.cpp-b12800/build/bin/llama-server ] && echo HAVE_BIN; true' 60 | grep -q HAVE_BIN || {
    x 'nvidia-smi --query-gpu=name --format=csv,noheader | grep -q L4 && echo IS_L4; true' 60 | grep -q IS_L4 || { echo "NOT L4: the cached llama.cpp build is for L4"; exit 1; }
    up "${LLAMA_BIN_TGZ:-local/llama-bin.tgz}" /content/mech/llama-bin.tgz
    x 'cd /content/mech && tar xzf llama-bin.tgz -C llama.cpp-b12800/build && rm llama-bin.tgz; true' 300 >/dev/null; }
  up colab/serve.sh /content/mech/serve.sh; up "${MECH_KEY_FILE:-local/key.txt}" /content/mech/key.txt
  # sandbox rootfs, once per VM (same cached export and chunked upload as remote_eval.sh)
  if ! x '[ -e /content/rootfs/bin/bash ] && echo HAVE_ROOTFS; true' 60 | grep -q HAVE_ROOTFS; then
    W=$(mktemp -d); command -v cygpath >/dev/null && W=$(cygpath -m "$W")
    mkdir "$W/chunks"; split -b 20m "${MECH_ROOTFS_CACHE:-local/mech-rootfs.tgz}" "$W/chunks/p_"
    x 'mkdir -p /content/chunks /content/rootfs; true' 60 >/dev/null
    for f in "$W"/chunks/p_*; do up "$f" "/content/chunks/$(basename "$f")" || { echo "ROOTFS UPLOAD FAILED"; exit 1; }; done
    x 'cat /content/chunks/p_* | tar xzf - -C /content/rootfs; rm -rf /content/chunks; true' 600 >/dev/null; rm -rf "$W"
  fi
  # harness (no training scripts), the two adapters v5 is built from, the trial code
  put "ls ./*.py | sed 's#^\./##' | grep -v -E '^(train|train_dpo|test_train_tools|weight_edit)\.py$' | tar -cf - -T -" \
      "mkdir -p /content/mech/harness/results /content/mech/harness/logs && tar -C /content/mech/harness -xf -" || { echo "UPLOAD FAILED harness"; exit 1; }
  for a in v3 v5dpo; do
    x "[ -f /content/we/$a/adapter_config.json ] && echo HAVE; true" 60 | grep -q HAVE ||
      put "tar -C local/adapters/$a -cf - ." "mkdir -p /content/we/$a && tar -C /content/we/$a -xf -" || { echo "UPLOAD FAILED $a"; exit 1; }
  done
  put "tar -cf - weight_edit.py train.py -C colab we_job.sh" "tar -C /content/we -xf -" || { echo "UPLOAD FAILED code"; exit 1; }
  x "cd /content/we && if [ ! -f started$F ]; then touch started$F; rm -f done$F; setsid nohup bash we_job.sh $F > /dev/null 2>&1 < /dev/null & fi; true" 60 >/dev/null
  x "[ -f /content/we/started$F ] && echo STARTED; true" 60 | grep -q STARTED && echo "WE STARTED $MODE" || { echo "START FAILED"; exit 1; }
fi

if [ "$CMD" = wait ]; then
  t0=$(date +%s); last=""
  while :; do
    o=$(x "tail -2 /content/we/$D/status.txt 2>/dev/null | cut -c1-300; tail -1 /content/we/job$F.log | cut -c1-200; [ -f /content/we/done$F ] && echo JOBDONE; true" 120 2>/dev/null)
    [ "$o" != "$last" ] && { echo "--- $(date -u +%T)"; echo "$o"; last=$o; }
    grep -q JOBDONE <<< "$o" && { echo WE_JOB_ENDED; break; }
    [ $(( $(date +%s) - t0 )) -gt $(( ${3:-55} * 60 )) ] && { echo WE_WAIT_TIMEOUT; break; }
    sleep 120
  done
fi

if [ "$CMD" = collect ]; then
  # summary, measurement, status, teacher transcripts, practice/gate episode files (gitignored logs/we), adapters
  x "cd /content/we && tar czf /content/we-out-$D.tgz job$F.log $D/summary.json $D/state.json $D/status.txt $D/meas.json $D/teacher-*.txt $D/ev-*.json $D/edits*.json $D/adapters $D/spec-*.json 2>/dev/null; ls -la /content/we-out-$D.tgz | cut -c1-120" 600
  for i in 1 2 3; do timeout 1800 ssh "${SSHO[@]}" "root@colab-$S" "cat /content/we-out-$D.tgz" > "logs/we/out-$D.tgz" && break; sleep 30; done
  tar --force-local -xzf "logs/we/out-$D.tgz" -C logs/we && echo "collected $(ls logs/we/$D | wc -l) files -> logs/we/$D"
  if [ "$MODE" = full ]; then  # held-out result files go where every other model's are
    x "cd /content/mech/harness && tar czf /content/we-ho.tgz results/ho-we-*.json logs/ho-we-*.log 2>/dev/null; true" 120 >/dev/null
    timeout 900 ssh "${SSHO[@]}" "root@colab-$S" "cat /content/we-ho.tgz" > logs/we/ho.tgz && tar --force-local -xzf logs/we/ho.tgz -C . && ls results/ho-we-* 2>/dev/null
  fi
  [ "${KEEP:-0}" = 1 ] || { colab stop -s "$S" </dev/null; }
  cu "we $MODE after"
  echo WE_COLLECTED
fi
