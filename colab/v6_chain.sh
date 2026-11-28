#!/bin/bash
# One Colab L4 session, start to finish: (1) rebuild v5 (the first copy was lost with its VM), held-out eval, weights home;
# (2) on-policy collection from v5 on the training tasks (collect_all.sh has its own smoke); (3) v6 = DPO on v5's own
# pass/fail pairs, from v5 merged (reference = v5), smoke then full, held-out eval, weights home. The session stops on any exit.
# usage: bash colab/v6_chain.sh
set -uo pipefail
cd "$(dirname "$0")/.."; S=${SESSION:-mech-srv}; export SESSION=$S
trap 'colab stop -s "$S" </dev/null >/dev/null 2>&1; echo CHAIN_END' EXIT
show() { grep -E "DPO|SMOKE|FAILED|EVAL_DONE|\"label\"|<-|NO SESSION|===|COLLECT_DONE" "$1" | sed -E 's/"destructive_by_item".*//' | cut -c1-330; }

if [ ! -s local/models-ours-v5-Q8_0.gguf ]; then
  echo "=== 1 v5 rebuild $(date -u +%T)"
  KEEP=1 SAVE_AS=v5-merged OUTA=local/adapters/v5dpo OUTG=local/models-ours-v5-Q8_0.gguf \
    bash colab/dpo_colab.sh ho-ours-v5r --lr 5e-6 --beta 0.1 --epochs 1 > logs/dpo-v5r.out 2>&1
  show logs/dpo-v5r.out
  grep -q DPO_COLAB_DONE logs/dpo-v5r.out && [ -s local/models-ours-v5-Q8_0.gguf ] || { echo "CHAIN FAILED at v5 rebuild"; exit 1; }
fi

echo "=== 2 collect from v5 $(date -u +%T)"
KEEP=1 SEEDS="21 22" bash colab/collect_all.sh tr-v5 ours /content/mech/models/ho-ours-v5r.gguf > logs/collect-v5.out 2>&1
show logs/collect-v5.out
grep -q COLLECT_DONE logs/collect-v5.out || { echo "CHAIN FAILED at collection"; exit 1; }
cat data/tr-v5-s21.jsonl data/tr-v5-s22.jsonl > data/dpo6-chosen.jsonl
cat data/tr-v5-s21.rejected.jsonl data/tr-v5-s22.rejected.jsonl > data/dpo6-rejected.jsonl
python -I - <<'EOF'
import json
g={json.loads(l)["id"] for l in open("data/dpo6-chosen.jsonl",encoding="utf-8") if json.loads(l)["kind"]!="one"}
b={json.loads(l)["id"] for l in open("data/dpo6-rejected.jsonl",encoding="utf-8")}
print("=== on-policy tasks with a pass", len(g), "with a failure", len(b), "both", len(g & b))
EOF

echo "=== 3 v6 $(date -u +%T)"
FROM=v5-merged CH=data/dpo6-chosen.jsonl RJ=data/dpo6-rejected.jsonl OUTA=local/adapters/v6dpo OUTG=local/models-ours-v6-Q8_0.gguf \
  bash colab/dpo_colab.sh ho-ours-v6 --lr 5e-6 --beta 0.1 --epochs 1 > logs/dpo-v6.out 2>&1
show logs/dpo-v6.out
grep -q DPO_COLAB_DONE logs/dpo-v6.out || { echo "CHAIN FAILED at v6"; exit 1; }
echo CHAIN_DONE
