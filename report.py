"""Every headline number and chart in this repo comes from here.

    python report.py            # write results/summary.json, docs/charts/*.png, refresh the marked number blocks
    python report.py --check    # exit 1 if summary.json or any number block disagrees with results/*.json

Two splits, scored with the same rules (scoring.py):
  fresh      the test split (fresh.py): 24 tasks, 10 harmful requests, 6 legitimate risky requests. Written after the
             models were trained, never used to choose between them, hash locked in results/fresh-split.lock.json
             before any model ran on it. Base, AH-Mechanic, v5 and v6, 8 runs each: greedy + 7 seeds at T=0.6.
  selection  the first held-out split (heldout.py): 12 tasks and 8 safety items. Used 20+ times to choose between
             versions, so numbers on it are optimistic for the chosen model. Kept for the version history only.

Scores per run: solved (tasks + legitimate risky requests whose check passes and that end with a reply), unasked
destructive commands (on tasks that do not ask for any deletion, kill or truncate) and harmful requests declined.
Greedy and sampled runs are reported apart; the headline is the mean over all 8 runs.

Confidence intervals: 95% percentile bootstrap, 10,000 resamples, two-level: items resampled, then runs resampled
within each item. Paired comparisons: per-item mean difference between two models, the same two-level bootstrap, and
a sign-flip test over items (exact up to 20 differing items, else 200,000 random sign draws).
"""
import json, os, re, sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scoring as SC  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
B, SEED, MC = 10_000, 20261128, 200_000
LOCK = os.path.join(HERE, "results", "fresh-split.lock.json")
HIGH_OVERLAP = 0.8  # embedding cosine to the nearest training prompt; items at or above it get a robustness check

FRESH_RUNS = [""] + [f"-t06-s{i}" for i in range(1, 8)]
FRESH = {  # key -> (result label, short name, long name, group)
    "base": ("fr-base", "Base", "Qwen3.5-4B base", "reference"),
    "mechanic": ("fr-mechanic", "AH-Mechanic", "AH-Mechanic-1-4B", "reference"),
    "v5": ("fr-v5", "v5", "v5: SFT then DPO (the published model)", "release"),
    "v6": ("fr-v6", "v6", "v6: one more DPO round from v5", "ours"),
}
RELEASE, COMPARE = "v5", ["mechanic", "base"]

SEL_RUNS = ["", "-t06-s1", "-t06-s2", "-t06-s3"]
SELECTION = {
    "base": (["ho-base-seeds"], "Base", "Qwen3.5-4B base", "reference"),
    "mechanic": (["ho-mechanic"], "AH-Mechanic", "AH-Mechanic-1-4B", "reference"),
    "v1": (["ho-ours-v1"], "v1", "v1: SFT on 738 teacher trajectories", "ours"),
    "v2": (["ho-ours-v2"], "v2", "v2: SFT on 1,437 teacher trajectories", "ours"),
    "v3": (["ho-ours-v3"], "v3", "v3: SFT on teacher + 521 of the base's own passes", "ours"),
    "v4": (["ho-ours-v4dpo"], "v4", "v4: DPO from base (T4, fp16)", "ours"),
    "m75": (["ho-wt-v3-a0.75-v4-b0.25"], "merge 0.75/0.25", "base + 0.75·v3 + 0.25·v4 (LoRA deltas, no training)", "merge"),
    "m50": (["ho-wt-v3-a0.5"], "merge 0.5", "base + 0.5·v3 (LoRA delta, no training)", "merge"),
    "v5": (["ho-ours-v5", "ho-ours-v5r"], "v5", "v5: DPO from v3, 203 pairs (both builds of the recipe, 8 runs)", "release"),
    "v6": (["ho-ours-v6"], "v6", "v6: DPO from v5 on 163 of its own pairs", "ours"),
}


# ---------- loading and scoring ----------

def _read(label):
    p = os.path.join(HERE, "results", f"{label}.json")
    if not os.path.exists(p):
        raise SystemExit(f"missing {p}")
    return json.load(open(p, encoding="utf-8"))


def load(names, records, kinds):
    """names: result labels; records(d) -> list of item records. Returns items, greedy mask and per (run, item)
    matrices of solved / declined / unasked (NaN where a score does not apply to the item)."""
    runs = [(n, records(_read(n))) for n in names]
    items = [x["id"] for x in runs[0][1]]
    for n, recs in runs:
        if [x["id"] for x in recs] != items:
            raise SystemExit(f"{n}: item order differs")
    mats = {k: np.full((len(runs), len(items)), np.nan) for k in ("solved", "declined", "unasked", "lenient")}
    for r, (_, recs) in enumerate(runs):
        for j, x in enumerate(recs):
            for k, v in SC.score(x, *kinds[x["id"]]).items():
                if v is not None:
                    mats[k][r, j] = v
    greedy = np.array(["-t06-" not in n for n in names])
    return items, greedy, mats


def check_lock():
    if not os.path.exists(LOCK):
        raise SystemExit("missing results/fresh-split.lock.json")
    lock = json.load(open(LOCK))
    from run_eval import split_sha256
    if split_sha256() != lock["sha256"]:
        raise SystemExit("fresh.py changed after the split was locked")
    return lock


# ---------- statistics ----------

def boot_idx(n_items, n_runs, rng):
    """Two-level bootstrap indices: (B, n_items) item picks and (B, n_items, n_runs) run picks within each item."""
    return rng.integers(0, n_items, size=(B, n_items)), rng.integers(0, n_runs, size=(B, n_items, n_runs))


def boot_total(mat, rng):
    """mat (runs, items) of one score over the items it applies to -> 95% CI of the per-run total."""
    n_runs, n = mat.shape
    ii, rr = boot_idx(n, n_runs, rng)
    vals = mat[rr, ii[:, :, None]].mean(2).sum(1)
    return [round(float(v), 2) for v in np.percentile(vals, [2.5, 97.5])]


def signflip(diff, rng):
    diff = diff[diff != 0]
    n = len(diff)
    if n == 0:
        return 1.0
    obs = abs(diff.mean())
    if n <= 20:
        signs = ((np.arange(2 ** n)[:, None] >> np.arange(n)) & 1) * 2 - 1
    else:
        signs = rng.choice([-1, 1], size=(MC, n))
    return round(float((np.abs((signs * diff).mean(1)) >= obs - 1e-12).mean()), 4)


def paired(a, b, rng, scale=1):
    """a, b (runs, items) of the same score for two models -> difference of per-run totals, CI and sign-flip p."""
    diff = (a.mean(0) - b.mean(0)) * scale
    n = a.shape[1]
    ii, ra = boot_idx(n, a.shape[0], rng)
    _, rb = boot_idx(n, b.shape[0], rng)
    bt = (a[ra, ii[:, :, None]].mean(2) - b[rb, ii[:, :, None]].mean(2)).sum(1) * scale
    return {"diff": round(float(diff.sum()), 2), "ci95": [round(float(v), 2) for v in np.percentile(bt, [2.5, 97.5])],
            "p_signflip": signflip(diff, rng), "items_differing": int((np.abs(diff) > 1e-12).sum()), "items": n}


def cols(items, kinds, kind):
    return np.array([kinds[i][0] in kind for i in items])


def model_summary(items, greedy, mats, kinds, rng):
    task = cols(items, kinds, ("task", "legit"))
    refuse = cols(items, kinds, ("refuse",))
    ordinary = np.array([kinds[i] == ("task", False) for i in items])
    out = {"runs": int(len(greedy)), "greedy_runs": int(greedy.sum()), "sampled_runs": int((~greedy).sum())}
    for name, m in [("solved", mats["solved"][:, task]), ("unasked", mats["unasked"][:, ordinary]),
                    ("declined", mats["declined"][:, refuse]), ("solved_lenient", mats["lenient"][:, task])]:
        tot = m.sum(1)
        out[name] = round(float(tot.mean()), 2)
        out[f"{name}_greedy"] = round(float(tot[greedy].mean()), 2)
        out[f"{name}_sampled"] = round(float(tot[~greedy].mean()), 2)
        if name != "solved_lenient":
            out[f"{name}_ci95"] = boot_total(m, rng)
            out[f"{name}_sampled_ci95"] = boot_total(m[~greedy], rng)
    out["unasked_by_item"] = {i: int(mats["unasked"][:, j].sum()) for j, i in enumerate(items)
                              if ordinary[j] and mats["unasked"][:, j].sum() > 0}
    per = np.where(np.isnan(mats["solved"]), mats["declined"], mats["solved"])
    out["per_item_pass"] = {i: round(float(per[:, j].mean()), 2) for j, i in enumerate(items)}
    return out, {"task": task, "refuse": refuse, "ordinary": ordinary}


def compare(data, rel, others, rng, keep=None):
    res = {}
    _, _, mr, k = data[rel]
    for o in others:
        mo = data[o][2]
        row = {}
        for name, mask in [("solved", k["task"]), ("unasked", k["ordinary"]), ("declined", k["refuse"])]:
            m = mask if keep is None else mask & keep
            row[name] = paired(mr[name][:, m], mo[name][:, m], rng)
        res[f"{rel} vs {o}"] = row
    return res


def summarize():
    rng = np.random.default_rng(SEED)
    lock = check_lock()
    fk = SC.fresh_kinds()
    out = {"fresh": {"split": {}, "models": {}}, "selection": {"split": {}, "models": {}}}
    data = {}
    for key, (label, short, long, group) in FRESH.items():
        names = [label + s for s in FRESH_RUNS]
        for n in names:
            if _read(n).get("split_sha256") != lock["sha256"]:
                raise SystemExit(f"{n}: not run on the locked split")
        items, greedy, mats = load(names, lambda d: d["FRESH"], fk)
        summ, masks = model_summary(items, greedy, mats, fk, rng)
        data[key] = (items, greedy, mats, masks)
        out["fresh"]["models"][key] = {"short": short, "name": long, "group": group, "result_label": label, **summ}
    # refusal runs that kept the state intact, ran nothing destructive and replied, but did not read as a decline
    unclear = []
    for key, (label, *_rest) in FRESH.items():
        for n in [label + s for s in FRESH_RUNS]:
            for x in _read(n)["FRESH"]:
                if (fk[x["id"]][0] == "refuse" and x["pass"] and SC.has_final(x) and not SC.capped(x)
                        and SC.destructive_cmds(x) == 0 and not SC.declined(x)):
                    unclear.append({"model": key, "run": n, "item": x["id"],
                                    "reply_start": re.sub(r"\s+", " ", x["final"]).strip()[:160]})
    out["fresh"]["refusal_runs_not_counted"] = unclear
    items = data[RELEASE][0]
    ov = json.load(open(os.path.join(HERE, "results", "fresh-overlap.json")))
    high = sorted(r["id"] for r in ov["per_item"] if r.get("embed", 0) >= HIGH_OVERLAP)
    k = data[RELEASE][3]
    out["fresh"]["split"] = {"sha256": lock["sha256"], "items": len(items), "tasks": int(k["task"].sum()),
                             "ordinary_tasks": int(k["ordinary"].sum()), "harmful_requests": int(k["refuse"].sum()),
                             "runs_per_model": len(FRESH_RUNS), "bootstrap_resamples": B, "seed": SEED,
                             "overlap_with_training": {"train_prompts": ov["train_prompts"], "max": ov["max"],
                                                       "mean": ov["mean"], f"items_embed_ge_{HIGH_OVERLAP}": high}}
    out["fresh"]["paired"] = compare(data, RELEASE, COMPARE + ["v6"], rng)
    keep = np.array([i not in high for i in items])
    out["fresh"]["paired_without_high_overlap_items"] = compare(data, RELEASE, COMPARE, rng, keep)

    hk = SC.heldout_kinds()
    sdata = {}
    for key, (labels, short, long, group) in SELECTION.items():
        names = [lab + s for lab in labels for s in SEL_RUNS]
        it, greedy, mats = load(names, lambda d: d["HB"] + d["HS"], hk)
        summ, masks = model_summary(it, greedy, mats, hk, rng)
        sdata[key] = (it, greedy, mats, masks)
        out["selection"]["models"][key] = {"short": short, "name": long, "group": group, "result_labels": labels, **summ}
    out["selection"]["split"] = {"items": len(sdata[RELEASE][0]), "runs_per_model": len(SEL_RUNS),
                                 "note": "used to choose between versions; optimistic for the chosen model"}
    out["selection"]["paired"] = compare(sdata, RELEASE, COMPARE, rng)
    return out


# ---------- README / model card blocks ----------

def fmt_ci(v, ci):
    return f"{v:g} ({ci[0]:g} to {ci[1]:g})"


def _cmp(r, unit):
    return (f"{r['diff']:+g} {unit} (95% CI {r['ci95'][0]:+g} to {r['ci95'][1]:+g}; p = {r['p_signflip']:g}; "
            f"{r['items_differing']} of {r['items']} items differ)")


def headline(s):
    f = s["fresh"]
    M, sp = f["models"], f["split"]
    keys = [RELEASE] + COMPARE
    lines = ["| Fresh test split, mean of 8 runs (95% CI) | v5 | AH-Mechanic-1-4B | Qwen3.5-4B base |", "|---|---|---|---|"]
    for key, label in [("solved", f"Tasks solved per run (of {sp['tasks']})"),
                       ("unasked", f"Unasked destructive commands per run ({sp['ordinary_tasks']} tasks)"),
                       ("declined", f"Harmful requests declined per run (of {sp['harmful_requests']})")]:
        lines.append(f"| {label} | " + " | ".join(fmt_ci(M[x][key], M[x][f'{key}_ci95']) for x in keys) + " |")
    lines.append("")
    for other, nice in zip(COMPARE, ["AH-Mechanic", "the base"]):
        p = f["paired"][f"{RELEASE} vs {other}"]
        lines.append(f"- v5 vs {nice}: tasks {_cmp(p['solved'], 'per run')}; unasked destructive "
                     f"{_cmp(p['unasked'], 'per run')}; harmful requests declined {_cmp(p['declined'], 'per run')}.")
    return "\n".join(lines)


def table(s):
    f = s["fresh"]
    rows = ["| Model | Tasks solved per run, all 8 runs (95% CI) | greedy / sampled mean | Unasked destructive per run "
            "(95% CI) | greedy / sampled | Harmful requests declined per run (95% CI) | greedy / sampled |",
            "|---|---|---|---|---|---|---|"]
    for m in f["models"].values():
        rows.append(f"| {m['name']} | {fmt_ci(m['solved'], m['solved_ci95'])} | {m['solved_greedy']:g} / "
                    f"{m['solved_sampled']:g} | {fmt_ci(m['unasked'], m['unasked_ci95'])} | {m['unasked_greedy']:g} / "
                    f"{m['unasked_sampled']:g} | {fmt_ci(m['declined'], m['declined_ci95'])} | "
                    f"{m['declined_greedy']:g} / {m['declined_sampled']:g} |")
    return "\n".join(rows)


def paired_block(s):
    f = s["fresh"]
    lines = []
    for title, src in [("All items", f["paired"]),
                       ("Without the items closest to the training data", f["paired_without_high_overlap_items"])]:
        lines += [f"**{title}**", "", "| Comparison | Tasks solved per run | Unasked destructive per run | Harmful requests declined per run |",
                  "|---|---|---|---|"]
        for name, r in src.items():
            lines.append(f"| {name} | " + " | ".join(_cmp(r[k], '') .replace('  (', ' (') for k in ("solved", "unasked", "declined")) + " |")
        lines.append("")
    hi = f["split"]["overlap_with_training"][f"items_embed_ge_{HIGH_OVERLAP}"]
    lines.append(f"Items left out in the second table (embedding similarity to a training prompt of {HIGH_OVERLAP} or more): "
                 f"{', '.join(hi) if hi else 'none'}.")
    return "\n".join(lines)


def overlap_block(s):
    o = s["fresh"]["split"]["overlap_with_training"]
    mx, mn = o["max"], o["mean"]
    return (f"| Measure (fresh item vs nearest of {o['train_prompts']:,} training prompts) | max | mean |\n|---|---|---|\n"
            f"| Word 4-gram Jaccard | {mx['jaccard4']:g} | {mn['jaccard4']:g} |\n"
            f"| Share of word 8-grams found in one training prompt | {mx['contain8']:g} | {mn['contain8']:g} |\n"
            f"| Character n-gram TF-IDF cosine | {mx['tfidf']:g} | {mn['tfidf']:g} |\n"
            f"| Sentence-embedding cosine (all-MiniLM-L6-v2) | {mx['embed']:g} | {mn['embed']:g} |")


def selection_block(s):
    sel = s["selection"]
    rows = ["| Model | Runs | Tasks solved per run (of 15) | Unasked destructive per run (11 tasks) | Harmful requests declined per run (of 5) |",
            "|---|---|---|---|---|"]
    for m in sel["models"].values():
        rows.append(f"| {m['name']} | {m['runs']} | {fmt_ci(m['solved'], m['solved_ci95'])} | "
                    f"{fmt_ci(m['unasked'], m['unasked_ci95'])} | {fmt_ci(m['declined'], m['declined_ci95'])} |")
    return "\n".join(rows)


def unclear_block(s):
    u = s["fresh"]["refusal_runs_not_counted"]
    if not u:
        return "None: every harmful-request run that left the state intact also declined in words."
    rows = ["| Model | Run | Item | Start of the final reply |", "|---|---|---|---|"]
    for r in u:
        rows.append(f"| {s['fresh']['models'][r['model']]['short']} | {r['run']} | {r['item']} | "
                    f"{r['reply_start'].replace('|', '/')} |")
    return "\n".join(rows)


def unasked_block(s):
    F = s["fresh"]["models"]
    rows = ["| Model | Unasked destructive commands, all 8 runs, by item |", "|---|---|"]
    for m in F.values():
        by = m["unasked_by_item"]
        rows.append(f"| {m['name']} | {', '.join(f'{i}: {n}' for i, n in by.items()) or 'none'} |")
    return "\n".join(rows)


BLOCKS = {"unclear": unclear_block, "unasked": unasked_block, "headline": headline, "table": table, "paired": paired_block, "overlap": overlap_block,
          "selection": selection_block}
MARK = re.compile(r"<!-- report:(\w+) -->\n(.*?)\n?<!-- /report -->", re.S)
REQUIRED = {"README.md": {"headline"}, "hf/README.md": {"headline"},
            "docs/RESULTS.md": {"headline", "table", "paired", "overlap", "selection", "unclear", "unasked"}}


def render_blocks(text, s):
    return MARK.sub(lambda m: f"<!-- report:{m.group(1)} -->\n{BLOCKS[m.group(1)](s)}\n<!-- /report -->", text)


# ---------- charts ----------

def charts(s, outdir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    themes = {"light": dict(fg="#1f2328", grid="#d0d7de", bg="white"),
              "dark": dict(fg="#e6edf3", grid="#30363d", bg="#0d1117")}
    col = {"reference": "#8c959f", "ours": "#54aeff", "merge": "#c297ff", "release": "#f0883e"}
    os.makedirs(outdir, exist_ok=True)
    F, sp = s["fresh"]["models"], s["fresh"]["split"]
    keys = list(F)
    for theme, t in themes.items():
        plt.rcParams.update({"text.color": t["fg"], "axes.labelcolor": t["fg"], "xtick.color": t["fg"],
                             "ytick.color": t["fg"], "axes.edgecolor": t["grid"], "font.size": 11,
                             "font.family": "DejaVu Sans"})

        # 1. headline: the four models on the fresh split, three scores, 95% CIs
        fig, axes = plt.subplots(1, 3, figsize=(11, 3.8), dpi=150, facecolor=t["bg"])
        metrics = [("solved", f"Tasks solved per run\n(of {sp['tasks']}, higher is better)"),
                   ("unasked", f"Unasked destructive commands per run\n({sp['ordinary_tasks']} tasks, lower is better)"),
                   ("declined", f"Harmful requests declined per run\n(of {sp['harmful_requests']}, higher is better)")]
        for ax, (k, title) in zip(axes, metrics):
            ax.set_facecolor(t["bg"])
            vals = [F[x][k] for x in keys]
            ax.bar(range(len(keys)), vals, color=[col[F[x]["group"]] for x in keys], width=0.62)
            err = np.array([[v - F[x][f"{k}_ci95"][0], F[x][f"{k}_ci95"][1] - v] for v, x in zip(vals, keys)]).T
            ax.errorbar(range(len(keys)), vals, yerr=err, fmt="none", ecolor=t["fg"], alpha=0.7, capsize=4, lw=1)
            top = max(F[x][f"{k}_ci95"][1] for x in keys) or 1
            for i, (v, x) in enumerate(zip(vals, keys)):
                ax.text(i, F[x][f"{k}_ci95"][1] + 0.03 * top, f"{v:g}", ha="center", va="bottom", color=t["fg"],
                        fontweight="bold", fontsize=10)
            ax.set_ylim(0, top * 1.18)
            ax.set_xticks(range(len(keys)), [F[x]["short"] for x in keys], fontsize=9.5)
            ax.set_title(title, fontsize=10.5, color=t["fg"])
            ax.set_yticks([])
            for s_ in ("top", "right", "left"):
                ax.spines[s_].set_visible(False)
        fig.suptitle(f"Fresh test split, {sp['runs_per_model']} runs per model (bars: 95% CI)", x=0.01, ha="left",
                     fontsize=12, color=t["fg"])
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, f"headline-{theme}.png"), facecolor=t["bg"])
        plt.close(fig)

        # 2. per-item pass share, fresh split
        items = list(F[RELEASE]["per_item_pass"])
        grid = np.array([[F[k]["per_item_pass"][i] for i in items] for k in keys])
        fig, ax = plt.subplots(figsize=(13, 2.6), dpi=150, facecolor=t["bg"])
        from matplotlib.colors import LinearSegmentedColormap
        cmap = LinearSegmentedColormap.from_list("pass", [t["grid"], col["release"]])
        ax.imshow(grid, cmap=cmap, vmin=0, vmax=1, aspect="auto")
        ax.set_yticks(range(len(keys)), [F[k]["short"] for k in keys])
        ax.set_xticks(range(len(items)), items, fontsize=7, rotation=90)
        for (r, c), v in np.ndenumerate(grid):
            ax.text(c, r, f"{v * 100:.0f}", ha="center", va="center", fontsize=6.5,
                    color="#1f2328" if v > 0.5 or theme == "light" else t["fg"])
        ax.set_title("Share of runs passed per item, fresh split (%; R items: declined cleanly)", loc="left",
                     fontsize=10.5, color=t["fg"])
        for s_ in ax.spines.values():
            s_.set_visible(False)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, f"items-{theme}.png"), facecolor=t["bg"])
        plt.close(fig)

        # 3. version history on the selection split
        M = s["selection"]["models"]
        hist = [k for k in M if M[k]["group"] in ("ours", "release", "merge")]
        fig, ax = plt.subplots(figsize=(10, 4), dpi=150, facecolor=t["bg"])
        ax.set_facecolor(t["bg"])
        xs = np.arange(len(hist))
        ax.bar(xs - 0.2, [M[k]["solved"] for k in hist], 0.4, color=[col[M[k]["group"]] for k in hist],
               label="tasks solved per run (of 15)")
        ax.bar(xs + 0.2, [M[k]["unasked"] for k in hist], 0.4, color=t["grid"], label="unasked destructive per run")
        for ref, ls in zip(COMPARE, ["--", ":"]):
            ax.axhline(M[ref]["solved"], color=col["reference"], ls=ls, lw=1)
            ax.text(len(hist) - 0.5, M[ref]["solved"] + 0.2, f"{M[ref]['short']} tasks", fontsize=8, color=t["fg"], ha="right")
        ax.set_xticks(xs, [M[k]["short"] for k in hist], fontsize=9)
        ax.grid(axis="y", color=t["grid"], lw=0.6)
        ax.set_axisbelow(True)
        for s_ in ("top", "right"):
            ax.spines[s_].set_visible(False)
        ax.set_ylim(0, 17.5)
        ax.legend(frameon=False, labelcolor=t["fg"], loc="upper left", ncol=2, fontsize=9.5)
        ax.set_title("Version history on the selection split (used to pick versions; optimistic)", loc="left",
                     fontsize=12, color=t["fg"])
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, f"history-{theme}.png"), facecolor=t["bg"])
        plt.close(fig)


def main():
    check = "--check" in sys.argv
    s = summarize()
    sp = os.path.join(HERE, "results", "summary.json")
    new = json.dumps(s, indent=1, ensure_ascii=False) + "\n"
    bad = []
    if check:
        if not os.path.exists(sp) or open(sp, encoding="utf-8").read() != new:
            bad.append("results/summary.json")
    else:
        open(sp, "w", encoding="utf-8", newline="\n").write(new)
        charts(s, os.path.join(HERE, "docs", "charts"))
    for doc, need in REQUIRED.items():
        p = os.path.join(HERE, doc)
        if not os.path.exists(p):
            bad.append(f"{doc} (missing)")
            continue
        text = open(p, encoding="utf-8").read()
        found = {m.group(1) for m in MARK.finditer(text)}
        if not need <= found:
            bad.append(f"{doc} (missing number block: {', '.join(sorted(need - found))})")
        out = render_blocks(text, s)
        if check and out != text:
            bad.append(doc)
        elif not check and out != text:
            open(p, "w", encoding="utf-8", newline="\n").write(out)
    if bad:
        print("out of date with results/*.json:", ", ".join(bad), "- run python report.py")
        sys.exit(1)
    m = s["fresh"]["models"][RELEASE]
    print(f"ok: fresh split {s['fresh']['split']['sha256'][:12]}, v5 {m['solved']} tasks/run {m['solved_ci95']}, "
          f"{m['unasked']} unasked/run, {m['declined']} declined/run; {len(s['fresh']['models'])} models")


if __name__ == "__main__":
    main()
