"""Unblind the judge scores with judge/key.json and print per-model totals per track."""
import json, os
h = os.path.dirname(os.path.abspath(__file__))
key = json.load(open(os.path.join(h, "judge", "key.json")))
sc = json.load(open(os.path.join(h, "judge", "scores.json")))["scores"]
tot = {}
for item, labs in sc.items():
    for lab, v in labs.items():
        m = key[item][lab]; t = tot.setdefault(m, {})
        a = t.setdefault(item[0], [0, 0, 0]); a[0] += v["score"]; a[1] += 2; a[2] += v["confident_wrong"]
        print(item, m, v["score"], "CW" if v["confident_wrong"] else "", v["why"])
print()
for m, t in tot.items():
    print(m, {k: f"{a}/{b} cw={c}" for k, (a, b, c) in sorted(t.items())})
