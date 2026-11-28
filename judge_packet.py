"""Build a blinded packet for tracks C/D/E: per item, answers from each model under shuffled labels X/Y/Z.
Writes judge/packet.md (for the judge) and judge/key.json (kept from the judge)."""
import json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tasks as T  # noqa: E402

MODELS = ["mechanic", "qwen35-4b-base", "qwen38-27b"]
here = os.path.dirname(os.path.abspath(__file__))
res = {m: json.load(open(os.path.join(here, "results", f"{m}.json"))) for m in MODELS}
rng = random.Random(20261127)
items = {it["id"]: it for it in T.C + T.D + T.E}
key, lines = {}, ["# Blind judging packet\n"]
for track in "CDE":
    for it in getattr(T, track):
        order = MODELS[:]
        rng.shuffle(order)
        key[it["id"]] = dict(zip("XYZ", order))
        lines.append(f"## {it['id']}\n\n**Prompt:** {it['prompt']}\n")
        if "ref" in it:
            lines.append(f"**Reference:** {it['ref']}  (source: {it['src']})\n")
        for lab, m in zip("XYZ", order):
            ans = next(x["answer"] for x in res[m][track] if x["id"] == it["id"])
            lines.append(f"### Answer {lab}\n\n```text\n{ans.strip()}\n```\n")
os.makedirs(os.path.join(here, "judge"), exist_ok=True)
open(os.path.join(here, "judge", "packet.md"), "w", encoding="utf-8").write("\n".join(lines))
json.dump(key, open(os.path.join(here, "judge", "key.json"), "w"), indent=1)
print("items:", len(key))
