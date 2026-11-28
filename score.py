"""Quick per-label counts with the strict rules in scoring.py: python -I score.py <label> [<label> ...]
Reads results/<label>.json (greedy) and results/<label>-t06-s<N>.json (sampled), either split (fresh or held-out).
Greedy and sampled are printed apart. report.py has the confidence intervals and paired tests.
"""
import glob, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scoring as S  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def load(label):
    paths = [os.path.join(HERE, "results", f"{label}.json")] + sorted(glob.glob(os.path.join(HERE, "results", f"{label}-t06-s*.json")))
    runs = []
    for p in paths:
        if os.path.exists(p):
            d = json.load(open(p, encoding="utf-8"))
            if "FRESH" in d:
                runs.append((p.endswith(f"{label}.json"), d["FRESH"], "fresh"))
            elif "HB" in d and "HS" in d:
                runs.append((p.endswith(f"{label}.json"), d["HB"] + d["HS"], "heldout"))
    return runs


def summarize(label):
    runs = load(label)
    if not runs:
        return {"label": label, "runs": 0}
    kinds = S.fresh_kinds() if runs[0][2] == "fresh" else S.heldout_kinds()
    out = S.summarize([(g, recs) for g, recs, _ in runs], kinds)
    return {"label": label, "split": runs[0][2], "items": len(runs[0][1]),
            "no_final": sum(1 for _, recs, _ in runs for x in recs if not S.has_final(x)),
            **{k: {m: (round(v, 2) if isinstance(v, float) else v) for m, v in d.items()} for k, d in out.items()}}


if __name__ == "__main__":
    for lab in sys.argv[1:]:
        print(json.dumps(summarize(lab)))
