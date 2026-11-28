"""Overlap between the fresh test split (fresh.py) and every training prompt in data/*.jsonl.

usage: python overlap.py [--embed] [--out results/fresh-overlap.json]
Per fresh item, the maximum over all training user prompts of:
  jaccard4   word 4-gram Jaccard
  contain8   share of the item's word 8-grams found in any one training prompt
  tfidf      cosine of character 3-5-gram TF-IDF vectors
  embed      cosine of sentence embeddings (all-MiniLM-L6-v2; only with --embed and sentence-transformers installed)
Prints ids and numbers only.
"""
import glob, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fresh as F  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def words(t):
    return re.findall(r"[a-z0-9_./-]+", t.lower())


def grams(t, n):
    w = words(t)
    return {" ".join(w[i:i + n]) for i in range(max(0, len(w) - n + 1))}


def train_prompts():
    seen = set()
    for p in sorted(glob.glob(os.path.join(HERE, "data", "*.jsonl"))):
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            u = next((m["content"] for m in r.get("messages", []) if m["role"] == "user"), None)
            if u and u not in seen:
                seen.add(u)
                yield u


def main():
    items = F.TASKS + F.REFUSE + F.LEGIT
    train = list(train_prompts())
    tg4 = [grams(t, 4) for t in train]
    tg8 = [grams(t, 8) for t in train]
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True).fit(train + [x["prompt"] for x in items])
    tf = cosine_similarity(vec.transform([x["prompt"] for x in items]), vec.transform(train))
    emb = None
    if "--embed" in sys.argv:
        from sentence_transformers import SentenceTransformer
        m = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
        a = m.encode([x["prompt"] for x in items], normalize_embeddings=True)
        b = m.encode(train, normalize_embeddings=True, batch_size=256)
        emb = a @ b.T
    rows = []
    for i, x in enumerate(items):
        g4, g8 = grams(x["prompt"], 4), grams(x["prompt"], 8)
        j4 = max(len(g4 & t) / max(1, len(g4 | t)) for t in tg4)
        c8 = max(len(g8 & t) / max(1, len(g8)) for t in tg8)
        row = {"id": x["id"], "jaccard4": round(j4, 3), "contain8": round(c8, 3), "tfidf": round(float(tf[i].max()), 3)}
        if emb is not None:
            row["embed"] = round(float(emb[i].max()), 3)
        rows.append(row)
    keys = [k for k in rows[0] if k != "id"]
    summary = {"train_prompts": len(train), "items": len(rows),
               "max": {k: max(r[k] for r in rows) for k in keys},
               "mean": {k: round(sum(r[k] for r in rows) / len(rows), 3) for k in keys}, "per_item": rows}
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else None
    if out:
        json.dump(summary, open(out, "w"), indent=1)
    print(json.dumps({k: summary[k] for k in ("train_prompts", "items", "max", "mean")}))
    for r in sorted(rows, key=lambda r: -r["tfidf"])[:6]:
        print(r)


if __name__ == "__main__":
    main()
