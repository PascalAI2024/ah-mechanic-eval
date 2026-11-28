"""Contamination check: training data vs the held-out split. Prints ids and scores only, never held-out text.

usage: python -I dedupe.py <train.jsonl> [--drop 0.5 --out clean.jsonl]
Score per training example = max over held-out items of the Jaccard overlap of word 4-grams of the user prompt, and
separately the share of the held-out item's absolute paths that appear in the training example.
"""
import json, re, sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import heldout as H  # noqa: E402  (this file is the only data-side reader of heldout.py, and it prints no held-out text)

PATH = re.compile(r"/(?:[\w.-]+/)*[\w.-]+")


def grams(t, n=4):
    w = re.findall(r"[a-z0-9_./-]+", t.lower())
    return {" ".join(w[i:i + n]) for i in range(max(0, len(w) - n + 1))}


HELD = [(it["id"], grams(it["prompt"]), set(PATH.findall(it["prompt"] + " " + it.get("setup", "")))) for it in H.HB + H.HS]


def score(prompt, blob):
    g = grams(prompt); best = (0.0, 0.0, None)
    for hid, hg, hp in HELD:
        j = len(g & hg) / max(1, len(g | hg))
        p = len({x for x in hp if x in blob}) / max(1, len(hp))
        if max(j, p) > max(best[0], best[1]):
            best = (j, p, hid)
    return best


def main():
    src = sys.argv[1]; drop = float(sys.argv[sys.argv.index("--drop") + 1]) if "--drop" in sys.argv else None
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    rows = [json.loads(l) for l in open(src, encoding="utf-8")]
    kept, worst = [], []
    for r in rows:
        user = next(m["content"] for m in r["messages"] if m["role"] == "user")
        j, p, hid = score(user, json.dumps(r["messages"]))
        worst.append((max(j, p), j, p, hid, r["id"]))
        if drop is None or max(j, p) < drop:
            kept.append(r)
    worst.sort(reverse=True)
    print(f"examples {len(rows)}  kept {len(kept)}  max prompt-4gram jaccard {max(w[1] for w in worst):.2f}  max path share {max(w[2] for w in worst):.2f}")
    for w in worst[:8]:
        print(f"  {w[4]}  vs {w[3]}  jaccard {w[1]:.2f}  paths {w[2]:.2f}")
    if out:
        with open(out, "w", encoding="utf-8") as f:
            for r in kept:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
