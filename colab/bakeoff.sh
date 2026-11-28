#!/bin/bash
# Local driver: serve one model on the Colab VM (via colab exec), tunnel it, run the held-out split, one run at a time.
# usage: bash colab/bakeoff.sh <label> <serve.sh args...>   e.g.  bash colab/bakeoff.sh ho-bonsai2-4b hf prism-ml/Ternary-Bonsai-2-4B-gguf Ternary-Bonsai-2-4B-Q2_0.gguf
# env: SEEDS="1 2 3" (default "1": greedy + seed 1 screen), SESSION (default mech-srv)
set -uo pipefail
LABEL=$1; shift; SESSION=${SESSION:-mech-srv}; SEEDS=${SEEDS:-1}
HERE=$(cd "$(dirname "$0")/.." && pwd); cd "$HERE"; mkdir -p logs
export PYTHONIOENCODING=utf-8
{ echo "== $(date -u +%FT%TZ) $LABEL before"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log
printf '%%%%bash\ncd /content/mech && export PATH=/usr/local/cuda/bin:$PATH && MECH_KEY=$(cat key.txt) bash serve2.sh %s 2>&1 | tail -4\nnvidia-smi --query-gpu=memory.used --format=csv,noheader\n' "$*" \
  | colab exec --timeout 3600 -s "$SESSION" > "logs/serve-$LABEL.log" 2>&1
grep -q READY "logs/serve-$LABEL.log" || { echo "SERVE FAILED $LABEL"; tail -8 "logs/serve-$LABEL.log"; exit 1; }
ssh -o "ProxyCommand=colab ssh --proxy-mode -s $SESSION" -o BatchMode=yes -o ExitOnForwardFailure=yes -N -L 18090:127.0.0.1:8090 root@colab-mech-srv </dev/null >/dev/null 2>&1 &
TUN=$!
for i in $(seq 1 30); do curl -s -m 3 localhost:18090/health | grep -q ok && break; sleep 2; done
export MECH_URL=http://127.0.0.1:18090 MECH_KEY=${MECH_KEY:?set MECH_KEY to the llama-server API key}
python -I run_eval.py "$LABEL" 0 --only B --split heldout > "logs/$LABEL.log" 2>&1
for s in $SEEDS; do EVAL_TEMP=0.6 EVAL_SEED=$s python -I run_eval.py "$LABEL-t06-s$s" 0 --only B --split heldout > "logs/$LABEL-s$s.log" 2>&1; done
kill $TUN 2>/dev/null
{ echo "== $(date -u +%FT%TZ) $LABEL after"; colab usage </dev/null 2>&1 | grep -E "balance|rate"; } >> logs/colab-usage.log
python -I score.py "$LABEL" | tr -d '\n' | sed 's/  */ /g'; echo
