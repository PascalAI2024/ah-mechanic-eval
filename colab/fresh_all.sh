#!/bin/bash
# The fresh-split rerun: every model on the locked split (fresh.py), same settings, one Colab GPU session.
# usage: bash colab/fresh_all.sh <queue file>    lines: "<key> <serve.sh args...>", results go to results/fr-<key>*.json
# Per model: serve, a smoke run of 4 items through load, run, score and save, then greedy + seeds 1-7 at T=0.6.
# A model whose smoke fails is skipped. Needs a live session (SESSION, default mech-srv) with llama.cpp, serve.sh
# and the key staged (run_all.sh / eval_ours.sh do that on a new VM).
set -uo pipefail
Q=${1:?queue file}; S=${SESSION:-mech-srv}
cd "$(dirname "$0")/.."; mkdir -p logs results
export PYTHONIOENCODING=utf-8 MECH_WORKERS=${MECH_WORKERS:-4}
SEEDS=${SEEDS:-1 2 3 4 5 6 7}; SMOKE_IDS=${SMOKE_IDS:-F01,F07,R01,L01}
SSHO=(-o "ProxyCommand=colab ssh --proxy-mode -s $S" -o BatchMode=yes -o ServerAliveInterval=30
      -o UserKnownHostsFile=${COLAB_KNOWN_HOSTS:-local/colab-known_hosts} -o StrictHostKeyChecking=accept-new)
x() { local i rc; for i in 1 2 3 4 5 6 7 8 9 10; do rc=0; timeout "${2:-3600}" ssh "${SSHO[@]}" "root@colab-$S" 'bash -s' <<< "$1" || rc=$?; [ $rc -ne 255 ] && return $rc; sleep 30; done; return 255; }
cu() { { echo "== $(date -u +%FT%TZ) $1"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log; }
ev() { bash colab/remote_eval.sh "$S" "$1" --only B --split fresh "${@:2}" > "logs/remote-$1.out" 2>&1; }

python -I -c "import sys; sys.path.insert(0,'.'); import report; report.check_lock()" || { echo "SPLIT NOT LOCKED"; exit 1; }
cu "fresh_all start $Q"
while read -r -u 3 K ARGS; do
  [ -z "${K:-}" ] || [ "${K:0:1}" = "#" ] && continue
  L=fr-$K; echo "=== $L $(date -u +%T)"; cu "$L before"
  x "pkill -x llama-server; sleep 2; cd /content/mech && export PATH=/usr/local/cuda/bin:\$PATH && MECH_KEY=\$(cat key.txt) bash serve.sh $ARGS 2>&1 | tail -3; true" 3600 > "logs/serve-$L.log" 2>&1
  grep -q READY "logs/serve-$L.log" || { echo "SERVE FAILED $L"; tail -5 "logs/serve-$L.log"; continue; }
  rm -f "results/$L-smoke.json"; ev "$L-smoke" --ids "$SMOKE_IDS"
  if ! python -I - "$L-smoke" "$SMOKE_IDS" <<'EOF'
import json, sys
sys.path.insert(0, "."); import scoring as S, run_eval
lab, ids = sys.argv[1], sys.argv[2].split(",")
d = json.load(open(f"results/{lab}.json", encoding="utf-8")); k = S.fresh_kinds()
assert d["split_sha256"] == json.load(open("results/fresh-split.lock.json"))["sha256"], "split hash"
assert [x["id"] for x in d["FRESH"]] == ids, "items"
assert not any(x.get("error") for x in d["FRESH"]), "server errors"
print("SMOKE", lab, [(x["id"], S.score(x, *k[x["id"]])) for x in d["FRESH"]])
EOF
  then echo "SMOKE FAILED $L"; continue; fi
  [ -s "results/$L.json" ] || ev "$L"
  for s in $SEEDS; do [ -s "results/$L-t06-s$s.json" ] || EVAL_TEMP=0.6 EVAL_SEED=$s ev "$L-t06-s$s"; done
  cu "$L after"
  echo "DONE $L $(ls results/$L.json results/$L-t06-s*.json 2>/dev/null | wc -l) runs"
done 3< "$Q"
x 'pkill -x llama-server; true' 60 >/dev/null
[ "${KEEP:-0}" = 1 ] || { colab stop -s "$S" </dev/null; cu "fresh_all stop"; }
echo FRESH_ALL_DONE
