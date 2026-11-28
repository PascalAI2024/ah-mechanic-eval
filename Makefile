.PHONY: report check selftest eval
report:          ## recompute results/summary.json, charts and the number blocks in the docs
	python report.py
check:           ## fail if any published number disagrees with results/*.json (what CI runs)
	python report.py --check
selftest:        ## every held-out fixture: reference passes, no-op fails (needs Docker)
	python -I selftest_heldout.py
eval:            ## held-out eval of a served model: make eval LABEL=ho-mine PORT=8090
	python -I run_eval.py $(LABEL) $(PORT) --only B --split heldout
	for s in 1 2 3; do EVAL_TEMP=0.6 EVAL_SEED=$$s python -I run_eval.py $(LABEL)-t06-s$$s $(PORT) --only B --split heldout; done
	python -I score.py $(LABEL)
