#!/bin/bash
# Re-attach to a job remote_eval.sh started on the VM: wait for done-<label>, then pull its results back.
# For when the local launcher was stopped or timed out while the VM job kept running.
# usage: bash colab/attach.sh <session> <label> [timeout s]
set -uo pipefail
S=${1:?session}; L=${2:?label}; TO=${3:-20000}
cd "$(dirname "$0")/.."
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
run() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout 120 ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
t0=$(date +%s)
until run "[ -f /content/mech/done-$L ] && echo DONE_\$(cat /content/mech/rc-$L); true" 2>/dev/null | grep -q DONE_; do
  [ $(( $(date +%s) - t0 )) -gt "$TO" ] && { echo "[attach] TIMEOUT $L"; exit 1; }
  sleep 60
done
W=$(mktemp -d); command -v cygpath >/dev/null && W=$(cygpath -m "$W"); trap 'rm -rf "$W"' EXIT
mkdir -p results logs data
for i in 1 2 3 4; do colab download -s "$S" "/content/mech/out-$L.tgz" "$W/out.tgz" && break; sleep $((10*i)); done
tar --force-local -xzf "$W/out.tgz" -C .
echo "[attach] collected $L: data $(cat data/$L.jsonl 2>/dev/null | wc -l) kept, $(cat data/$L.rejected.jsonl 2>/dev/null | wc -l) rejected"
