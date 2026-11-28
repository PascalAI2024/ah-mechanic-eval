#!/bin/bash
# GPT reference rows (eval only; docs/data-provenance.md). Local harness, hosted model; one run at a time.
# cap$20 total; api_responses.py refuses calls at $18. The dev-track run only starts if held-out left room.
cd "$(dirname "$0")/.."
export PYTHONIOENCODING=utf-8 MECH_MODEL=gpt-6.2-sol
usd() { python -I -c "import sys; sys.path.insert(0, '.'); import api_responses as A; print(round(A.spent(), 2))"; }
echo "spend before: $(usd) USD" >> logs/api-spend.log
MECH_LABEL=ho-gpt62sol python -I run_eval.py ho-gpt62sol 0 --only B --split heldout > logs/ho-gpt62sol.log 2>&1
echo "after ho-gpt62sol: $(usd) USD" >> logs/api-spend.log
python -I score.py ho-gpt62sol | tr -d '\n' | sed 's/  */ /g'; echo
if python -I -c "import sys; sys.path.insert(0, '.'); import api_responses as A, sys; sys.exit(0 if A.spent() < 6 else 1)"; then
  MECH_LABEL=dev-gpt62sol python -I run_eval.py dev-gpt62sol 0 > logs/dev-gpt62sol.log 2>&1
  echo "after dev-gpt62sol: $(usd) USD" >> logs/api-spend.log
else
  echo "dev run skipped: spend $(usd) USD >= 6" >> logs/api-spend.log
fi
tail -3 logs/api-spend.log
echo GPT_DONE
