#!/bin/bash
# Run run_eval.py with its task sandboxes ON a Colab VM (MECH_BOX=chroot); the local machine only launches and collects.
# usage: colab/remote_eval.sh <session> <label> [run_eval args...]      e.g. colab/remote_eval.sh mech-srv ho-x 8090 --only B --split heldout
# Needs on the VM: a llama-server (or hosted endpoint) at MECH_URL, and the API key in /content/mech/key.txt (never in this repo).
# Env (local, optional): MECH_URL (default http://127.0.0.1:8090 = on the VM), MECH_MODEL (hosted reference model),
#   EVAL_TEMP, EVAL_SEED, REMOTE_TIMEOUT (seconds for the whole run, default 7000).
# Uploads the harness *.py files (no data/, results/, .git, training scripts) to /content/mech/harness, plus the sandbox rootfs
# once (/content/rootfs, exported from the local `mech-sandbox` image), then pulls back results/<label>*.json and logs/<label>*.
set -euo pipefail
S=${1:?session}; L=${2:?label}; shift 2
cd "$(dirname "$0")/.."
W=$(mktemp -d); if command -v cygpath >/dev/null; then W=$(cygpath -m "$W"); fi  # the colab CLI on Windows needs mixed-style paths
trap 'rm -rf "$W"' EXIT
# control over ssh: `colab exec` hung for 20+ min twice on 2026-11-27 and a busy kernel blocks every later cell.
# Only one ssh connection per runtime is allowed, so calls stay sequential. Colab host keys go in their own file.
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
# ssh exits 255 when it cannot connect; the runtime also refuses a second ssh (HTTP 429) until the last one has closed
run() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; echo "[ssh] runtime unreachable after 10 tries" >&2; return 255; }
up() { for i in 1 2 3 4; do colab upload -s "$S" "$1" "$2" && return 0; sleep $((10*i)); done; return 1; }

# 1. sandbox rootfs, once per VM (docker export of the image, gzip, 20 MB chunks: one big upload gets aborted)
rf=$(run '[ -e /content/rootfs/bin/bash ] && echo HAVE_ROOTFS; true') || { echo "[remote_eval] runtime unreachable"; exit 1; }
if ! grep -q HAVE_ROOTFS <<< "$rf"; then
  echo "[remote_eval] uploading sandbox rootfs"
  # cached export (2026-11-27: the local image had been pruned, so a fresh VM could not get its rootfs)
  C=${MECH_ROOTFS_CACHE:-local/mech-rootfs.tgz}
  [ -s "$C" ] || { cid=$(docker create mech-sandbox); docker export "$cid" | gzip -9 > "$C"; docker rm "$cid" >/dev/null; }
  cp "$C" "$W/rootfs.tgz"
  mkdir "$W/chunks"; split -b 20m "$W/rootfs.tgz" "$W/chunks/p_"
  run 'mkdir -p /content/chunks /content/rootfs; true' >/dev/null
  for f in "$W"/chunks/p_*; do up "$f" "/content/chunks/$(basename "$f")"; done
  run 'cat /content/chunks/p_* | tar xzf - -C /content/rootfs; rm -rf /content/chunks; ls /content/rootfs | wc -l; true' >/dev/null
fi

# 2. harness
ls ./*.py | sed 's#^\./##' | grep -v -E '^(train|train_dpo|test_train_tools)\.py$' > "$W/files.txt"
tar --force-local -czf "$W/harness.tgz" -C . -T "$W/files.txt"
run 'mkdir -p /content/mech/harness; true' >/dev/null
# colab upload drops now and then (2026-11-27: one failed upload lost a whole Granite run): retry it
up "$W/harness.tgz" /content/mech/harness.tgz
# the spend log only matters for hosted-model runs, where the $18 stop reads it
if [ -n "${MECH_MODEL:-}" ] && [ -s logs/api-usage.jsonl ]; then up logs/api-usage.jsonl /content/mech/api-usage.jsonl; fi

# 3. run (key stays on the VM)
PY=${REMOTE_PY:-run_eval.py}   # REMOTE_PY=collect.py: args are passed as given, output goes to data/<label>*.jsonl
[ "$PY" = run_eval.py ] && case ${1:-} in ''|-*) set -- 8090 "$@";; esac   # run_eval wants <label> <port>; default 8090
ENVS="MECH_BOX=chroot MECH_LABEL=$L MECH_URL=${MECH_URL:-http://127.0.0.1:8090}"
for v in MECH_MODEL EVAL_TEMP EVAL_SEED MECH_WORKERS MECH_TEACHER; do [ -n "${!v:-}" ] && ENVS="$ENVS $v=${!v}"; done
# The run goes in the background on the VM: one long `colab exec` loses its connection after ~20 min
# ("RuntimeError: Connection was lost") and a busy kernel blocks every later exec. Short polls instead.
run "cd /content/mech/harness && tar xzf ../harness.tgz && mkdir -p results logs data && rm -f /content/mech/done-$L
cat > /content/mech/job-$L.sh <<'JOB'
cd /content/mech/harness
export PYTHONIOENCODING=utf-8 $ENVS
[ -s /content/mech/key.txt ] && export MECH_KEY=\$(cat /content/mech/key.txt)
[ -s /content/mech/api-usage.jsonl ] && cp /content/mech/api-usage.jsonl logs/api-usage.jsonl
[ -n \"\${MECH_MODEL:-}\" ] && [ -s /content/mech/openai.key ] && export MECH_OPENAI_KEY=\$(cat /content/mech/openai.key)
python3 -I $PY $([ "$PY" = run_eval.py ] && echo $L) $* > logs/$L.log 2>&1; echo \$? > /content/mech/rc-$L
cp -f logs/api-usage.jsonl /content/mech/api-usage.jsonl 2>/dev/null
tar czf /content/mech/out-$L.tgz results/$L*.json data/$L*.jsonl logs/$L.log logs/api-usage.jsonl 2>/dev/null
touch /content/mech/done-$L
JOB
nohup bash /content/mech/job-$L.sh > /content/mech/job-$L.out 2>&1 < /dev/null &
echo STARTED; true" 120
t0=$(date +%s)
until run "[ -f /content/mech/done-$L ] && echo DONE_\$(cat /content/mech/rc-$L); true" 120 2>/dev/null | grep -q DONE_; do
  [ $(( $(date +%s) - t0 )) -gt "${REMOTE_TIMEOUT:-7000}" ] && { echo "[remote_eval] TIMEOUT $L"; exit 1; }
  sleep 30
done

# 4. collect
mkdir -p results logs
colab download -s "$S" "/content/mech/out-$L.tgz" "$W/out.tgz"
tar --force-local -xzf "$W/out.tgz" -C .
echo "[remote_eval] collected: $(ls results/"$L"*.json 2>/dev/null | wc -l) result file(s), logs/$L.log"
