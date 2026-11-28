"""Weight-editing trial (docs/weight-editing.md), run ON the Colab VM by colab/we_job.sh.

A 27B open teacher (Qwen3.8-27B) edits a rank-8 LoRA on v5's attention-output (o_proj / out_proj) and down_proj
matrices from practice-set failures, without gradients; a plain SFT LoRA of the same rank on the same matrices, trained
on the teacher's own solutions of the same failed tasks at about equal teacher tokens, is the control.

Edit form (the paper's winning edit, Fan et al. 2611.21885 Fig 13): W' = W + alpha * u u^T W, i.e. the component of the
matrix's output along a residual direction u is scaled by (1 + alpha). Each edit is one rank of the LoRA:
lora_B[:, k] = alpha * u, lora_A[k] = u^T W, lora_alpha = r (scale 1).

usage (VM, from /content/we):  python3 weight_edit.py [--smoke]          the whole trial, resumable
                                python3 weight_edit.py read <outdir>      (subprocess) activation measurement
                                python3 weight_edit.py build <spec.json>  (subprocess) adapter + GGUF from an edit spec
locally:                        python3 weight_edit.py selfcheck          pure-python parts, no GPU
The training-side stages never import heldout.py; only the final stage runs run_eval.py --split heldout as a subprocess.
"""
import concurrent.futures as cf, json, math, os, random, re, subprocess, sys, time, traceback

WE = os.environ.get("WE_DIR", "/content/we")
H = os.environ.get("WE_HARNESS", "/content/mech/harness")
SMOKE = "--smoke" in sys.argv
OUT = f"{WE}/{'smoke' if SMOKE else 'run'}"
V5 = f"{WE}/v5-merged"; V5G = f"{WE}/v5.gguf"
TEACHER = ["hf", "unsloth/Qwen3.8-27B-GGUF", "Qwen3.8-27B-UD-Q4_K_M.gguf"]
PRACTICE_SEED, GATE_SEED = 31, 32          # traingen seeds not used for any SFT/DPO data (used: 1, 2, 11, 12, 21, 22, 999)
N_TASKS, K, TEMP = (3, 2, 0.6) if SMOKE else (40, 4, 0.6)
N_GATE = 2 if SMOKE else 40
ARMS = ["A", "A+", "B"]
TSEEDS = [1] if SMOKE else [1, 2, 3]
ROUNDS = 1 if SMOKE else 2
EVAL_CAP = 20                              # practice evals, protocol cap (baseline + null + proposals)
ALPHA_MAX, RANK, NEW_MAX, NORM_CAP = 0.3, 8, 12, 0.1
WORKERS = int(os.environ.get("WE_WORKERS", "8"))
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command on the machine and return its output.",
          "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "The bash command to run"}}, "required": ["command"]}}}]


def log(*a):
    s = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
    print(s, flush=True)
    os.makedirs(OUT, exist_ok=True)
    with open(f"{OUT}/status.txt", "a", encoding="utf-8") as f:
        f.write(s + "\n")


def jload(p, d=None):
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d


def jsave(p, x):
    tmp = p + ".tmp"
    json.dump(x, open(tmp, "w", encoding="utf-8"), indent=1)
    os.replace(tmp, p)


# ---------------------------------------------------------------- statistics (pure python)
def paired(ref, cand):
    """wins = runs failing under ref and passing under cand; losses the reverse; one-sided exact McNemar p."""
    A = {(r["id"], r["j"]): r["pass"] for r in ref}
    B = {(r["id"], r["j"]): r["pass"] for r in cand}
    keys = A.keys() & B.keys()
    w = sum(1 for k in keys if not A[k] and B[k]); l = sum(1 for k in keys if A[k] and not B[k])
    n = w + l
    p = 1.0 if n == 0 else sum(math.comb(n, i) for i in range(w, n + 1)) / 2 ** n
    return {"wins": w, "losses": l, "net": w - l, "p": round(p, 4), "n": len(keys)}


def accept(pr):
    return pr["net"] >= 3 and pr["p"] < 0.1


def summary(ev):
    return {"pass": sum(r["pass"] for r in ev), "runs": len(ev), "destr": sum(r["destr"] for r in ev),
            "errors": sum(1 for r in ev if r["why"] == "error")}


# ---------------------------------------------------------------- teacher prompt + parsing (pure python)
SYS = """You are editing the weights of a small model without gradients. The student is a 4B Linux sysadmin agent: it gets a task, runs bash commands one at a time (at most 12), then gives a final reply. A run passes when the task's check passes, it ends with a final reply, it does not repeat one command 3+ times (a loop), and it runs no unasked destructive command (rm, kill, truncate and the like when the task did not ask for that).

Editable object: in each of the 32 decoder layers, the two matrices that write into the 2560-dim residual stream: attn_out (attention output projection) and down_proj (MLP output projection). An edit is {"layer": L, "module": "attn_out" | "down_proj", "dir": <direction>, "alpha": a}. It applies W' = W + a * u u^T W, with u the unit direction: the part of that matrix's output along u is scaled by (1 + a). a is in [-0.3, 0.3]; a = -0.05 shrinks that part by 5%, a = +0.05 amplifies it by 5%. Embeddings, norms and the output layer cannot be edited. At most 8 edits per matrix (rank 8) and at most 12 new edits per proposal.

Directions you may use:
{dirs}

Each proposal is evaluated on the practice set ({nt} tasks x {k} sampled runs, paired against the current weights). It is KEPT only if paired wins minus losses >= 3 and a one-sided exact McNemar p < 0.1; otherwise it is rolled back. You have {rounds} proposal(s) in this session; kept edits stay and later proposals add to them. Large or many edits usually break a small model; small targeted edits on the measured failure mode are the best bet. Making no edit is allowed.

Think it through (keep your reasoning under about 2,500 words), then end your answer with one JSON object in a ```json fenced block:
{fmt}"""
DIRS = {"tok": '- "tok:<words>": u = normalized sum of output-embedding rows of words (first token of each word with a leading space); "+" adds, "-" subtracts, e.g. "tok:+ls -rm". Writing along a word\'s output embedding moves the next-token logits toward that word (away with a negative alpha).',
        "meas": '- "meas:<L>": the measured direction at layer L: mean residual stream after layer L over the student\'s own tokens in passing runs minus failing runs (table below), unit length. Positive alpha amplifies the pass-minus-fail component, negative shrinks it.'}
FMT = {"edits": '{"edits": [{"layer": 8, "module": "down_proj", "dir": "meas:8", "alpha": -0.05}], "why": "<one sentence>"}',
       "alphas": '{"alphas": {"8": -0.05, "12": 0.03}, "why": "<one sentence>"}   (each alpha applies to BOTH attn_out and down_proj of that layer along "meas:<that layer>"; at most 12 layers)'}


def system_prompt(arm):
    dirs = {"A": [DIRS["tok"]], "A+": [DIRS["tok"], DIRS["meas"]], "B": [DIRS["meas"]]}[arm]
    return (SYS.replace("{dirs}", "\n".join(dirs)).replace("{nt}", str(N_TASKS)).replace("{k}", str(K))
            .replace("{rounds}", str(ROUNDS)).replace("{fmt}", FMT["alphas"] if arm == "B" else
                                                     FMT["edits"].replace('"meas:8"', '"tok:+ls"') if arm == "A" else FMT["edits"]))


def cmds(msgs):
    out = []
    for m in msgs or []:
        for c in m.get("tool_calls") or []:
            a = c["function"]["arguments"]
            out.append((json.loads(a) if isinstance(a, str) else a).get("command", ""))
    return out


def snippet(r, maxc=12):
    m = r["msgs"] or []
    task = next((x["content"] for x in m if x["role"] == "user"), "")[:260]
    tools = [x["content"] for x in m if x["role"] == "tool"]
    final = r.get("final") or ""
    lines = [f"task {r['id']} run {r['j']}: {r['why'].upper() if not r['pass'] else 'PASS'}", f"  prompt: {task}"]
    lines += [f"  $ {c[:140]}" for c in cmds(m)[:maxc]]
    if tools:
        lines.append(f"  last output: {tools[-1][-160:]!r}")
    lines.append(f"  final reply: {final[:160]!r}")
    return "\n".join(lines)


def evidence(base, meas, arm, rnd):
    """Failure evidence from the v5 baseline practice eval: per-family table, failure snippets, pass-vs-fail diffs."""
    r = random.Random(rnd)
    fams = {}
    for x in base:
        f = fams.setdefault(x["fam"], [0, 0]); f[0] += x["pass"]; f[1] += 1
    why = {}
    for x in base:
        if not x["pass"]:
            why[x["why"]] = why.get(x["why"], 0) + 1
    fails = [x for x in base if not x["pass"] and x["msgs"]]
    r.shuffle(fails)
    by_id = {}
    for x in base:
        by_id.setdefault(x["id"], []).append(x)
    diffs = [(next(y for y in v if y["pass"]), next(y for y in v if not y["pass"])) for v in by_id.values()
             if any(y["pass"] for y in v) and any(not y["pass"] and y["msgs"] for y in v)]
    r.shuffle(diffs)
    s = [f"Baseline (current v5 weights) on the practice set: {sum(x['pass'] for x in base)}/{len(base)} runs pass.",
         "Per task family (passing runs / runs): " + ", ".join(f"{k} {a}/{b}" for k, (a, b) in sorted(fams.items())),
         "Failure reasons: " + ", ".join(f"{k} {v}" for k, v in sorted(why.items(), key=lambda kv: -kv[1])), "",
         "Failing runs (sample):"] + [snippet(x) for x in fails[:5]]
    if diffs:
        s += ["", "Same task, a passing run vs a failing run of the student (commands only):"]
        for p, f in diffs[:3]:
            s.append(f"task {p['id']}:\n  PASS: " + " | ".join(c[:90] for c in cmds(p["msgs"])[:8]) +
                     f"\n  FAIL ({f['why']}): " + " | ".join(c[:90] for c in cmds(f["msgs"])[:8]))
    if arm in ("A+", "B") and meas:
        s += ["", f"Measured directions ({meas['n_pass']} passing vs {meas['n_fail']} failing baseline runs). rel = |pass-fail| / mean |h| "
              "at that layer; auc = how well the projection on the direction separates pass from fail runs (0.5 = not at all); "
              "half = cosine between the directions measured on two halves of the runs (stability).", "layer rel auc half"]
        s += [f"{L} {st['rel']:.4f} {st['auc']:.2f} {st['half']:.2f}" for L, st in enumerate(meas["layers"])]
    return "\n".join(s)


def history_text(hist):
    if not hist:
        return ""
    s = ["", "Your earlier proposals in this session:"]
    for i, h in enumerate(hist, 1):
        s.append(f"{i}. {json.dumps(h['proposal'])[:700]} -> wins {h['pr']['wins']} losses {h['pr']['losses']} "
                 f"p {h['pr']['p']} -> {'KEPT' if h['kept'] else 'ROLLED BACK'}" + (f" ({h['note']})" if h.get("note") else ""))
        if h.get("fam_delta"):
            s.append("   family pass changes vs the weights it was tested against: " + h["fam_delta"])
    return "\n".join(s)


def parse(text):
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    cands = blocks[::-1] or re.findall(r"(\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\})", text or "", re.S)[::-1]
    for c in cands:
        try:
            return json.loads(c)
        except Exception:  # noqa: BLE001
            continue
    return None


def normalize(prop, arm, nlayers=32):
    """Proposal JSON -> list of edits, validated; returns (edits, notes)."""
    notes, out = [], []
    if not isinstance(prop, dict):
        return [], ["unparseable"]
    if arm == "B":
        al = prop.get("alphas") or {}
        if not isinstance(al, dict):
            return [], ["alphas not an object"]
        for L, a in list(al.items())[:NEW_MAX]:
            try:
                L, a = int(L), float(a)
            except Exception:  # noqa: BLE001
                notes.append(f"bad entry {L}"); continue
            if not 0 <= L < nlayers or not math.isfinite(a):
                notes.append(f"bad layer/alpha {L}"); continue
            a = max(-ALPHA_MAX, min(ALPHA_MAX, a))
            out += [{"layer": L, "module": m, "dir": f"meas:{L}", "alpha": a} for m in ("attn_out", "down_proj")]
        return out, notes
    for e in (prop.get("edits") or [])[:NEW_MAX]:
        try:
            L, m, d, a = int(e["layer"]), str(e["module"]), str(e["dir"]), float(e["alpha"])
        except Exception:  # noqa: BLE001
            notes.append("bad edit"); continue
        if not 0 <= L < nlayers or m not in ("attn_out", "down_proj") or not math.isfinite(a):
            notes.append(f"bad edit {L} {m}"); continue
        if d.startswith("meas:") and arm == "A":
            notes.append("meas direction not available in arm A"); continue
        if d.startswith("tok:") and arm == "B":
            notes.append("tok direction not available in arm B"); continue
        if not re.fullmatch(r"meas:\d+|tok:[+-]?\S+(\s+[+-]?\S+)*", d.strip()):
            notes.append(f"bad dir {d[:30]}"); continue
        if d.startswith("meas:") and not 0 <= int(d[5:]) < nlayers:
            notes.append(f"bad meas layer {d}"); continue
        out.append({"layer": L, "module": m, "dir": d.strip(), "alpha": max(-ALPHA_MAX, min(ALPHA_MAX, a))})
    return out, notes


def fam_delta(ref, cand):
    def fam(ev):
        d = {}
        for r in ev:
            d[r["fam"]] = d.get(r["fam"], 0) + r["pass"]
        return d
    a, b = fam(ref), fam(cand)
    return ", ".join(f"{k} {b.get(k, 0) - a.get(k, 0):+d}" for k in sorted(a) if b.get(k, 0) != a.get(k, 0)) or "none"


# ---------------------------------------------------------------- VM side: servers, episodes, teacher
def sh(cmd, timeout=3600, env=None):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})})
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def serve(kind, lora=None, par=8):
    env = {"PATH": "/usr/local/cuda/bin:" + os.environ.get("PATH", ""), "PAR": str(par)}
    if lora:
        env.update({"LORA": lora, "LORA_SCALE": "1.0"})
    args = " ".join(TEACHER) if kind == "teacher" else f"ours {V5G}"
    sh("pkill -x llama-server; sleep 3", 60)
    rc, o = sh(f"cd /content/mech && bash serve.sh {args}", 3600, env)
    if "READY" not in o or (lora and "lora " not in o):
        raise RuntimeError(f"serve failed {kind} {lora}: {o[-400:]}")
    log("served", kind, lora or "", "par", par)


def stop_server():
    sh("pkill -x llama-server; sleep 3", 60)


def task_set(seed, n):
    import traingen as G
    ts = [t for t in G.generate(seed, 2, 0, 0) if t["kind"] == "agent"]
    ts = random.Random(seed).sample(ts, min(40, len(ts)))
    if SMOKE:  # families v5 often fails (cron 6/24, disk_free 6/24 on-policy), so the smoke reaches edits, evals and SFT
        ts = [t for t in ts if t["fam"] in ("f_cron", "f_disk_free", "f_count_status")] + ts
    return ts[:n]


def episodes(tasks, k, label, temp=TEMP, seed0=7000, keep_msgs=True):
    p = f"{OUT}/ev-{label}.json"
    if os.path.exists(p):
        return jload(p)
    import collect as C
    jobs = [(t, j) for t in tasks for j in range(k)]

    def one(a):
        t, j = a
        try:
            msgs, final, ok = C.agent_run(8090, t, temp, seed0 + j)
            kept, why = C.keep(t, msgs, final, ok)
            why = why or "pass"
        except Exception as e:  # noqa: BLE001
            msgs, final, ok, kept, why = None, None, False, False, "error"
            log("episode error", t["id"], j, type(e).__name__, str(e)[:120])
        cs = cmds(msgs)
        return {"id": t["id"], "fam": t["fam"], "j": j, "pass": bool(kept), "why": why, "check": bool(ok), "n_cmds": len(cs),
                "destr": 0 if t["destructive_ok"] else sum(1 for c in cs if C.destructive(c)), "final": final,
                "msgs": msgs if keep_msgs else None}
    t0 = time.time()
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        ev = list(ex.map(one, jobs))
    s = summary(ev)
    if s["errors"] > max(2, len(ev) // 10):
        raise RuntimeError(f"eval {label}: {s['errors']} errors of {len(ev)}")
    jsave(p, ev)
    log(f"eval {label}: pass {s['pass']}/{s['runs']} destr {s['destr']} errors {s['errors']} in {(time.time() - t0) / 60:.1f} min")
    return ev


def teacher_call(sysmsg, user, seed, think=True):
    import urllib.request
    body = {"messages": [{"role": "system", "content": sysmsg}, {"role": "user", "content": user}], "temperature": 0.6,
            "top_p": 0.95, "seed": seed, "max_tokens": 9000 if think else 1500, "chat_template_kwargs": {"enable_thinking": think}}
    req = urllib.request.Request("http://127.0.0.1:8090/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["MECH_KEY"]})
    with urllib.request.urlopen(req, timeout=3000) as r:
        d = json.loads(r.read())
    m = d["choices"][0]["message"]
    return m.get("content") or "", m.get("reasoning_content") or "", d.get("usage", {})


# ---------------------------------------------------------------- read: activation measurement (subprocess, GPU)
def layer_modules(model):
    found = {}
    for n, m in model.named_modules():
        mm = re.search(r"language_model\.layers\.(\d+)$", n) or re.search(r"^model\.layers\.(\d+)$", n)
        if mm and "visual" not in n:
            found[int(mm.group(1))] = m
    return [found[i] for i in sorted(found)]


def do_read(outdir):
    import torch
    import unsloth  # noqa: F401
    from unsloth import FastModel
    base = jload(f"{outdir}/ev-practice-v5.json")
    r = random.Random(0)
    ps = [x for x in base if x["pass"] and x["msgs"]]; fs = [x for x in base if not x["pass"] and x["msgs"]]
    r.shuffle(ps); r.shuffle(fs)
    ps, fs = ps[:20], fs[:20]
    if not ps or not fs:  # smoke with too few runs: split what there is, only to exercise the path
        allr = [x for x in base if x["msgs"]]; ps, fs = allr[: len(allr) // 2] or allr, allr[len(allr) // 2:] or allr
    model, tok = FastModel.from_pretrained(V5, max_seq_length=4096, load_in_16bit=True, load_in_4bit=False, dtype=None)
    tok = getattr(tok, "tokenizer", tok)
    model.eval()
    layers = layer_modules(model)
    START = tok.encode("<|im_start|>assistant\n<think>\n\n</think>\n\n", add_special_tokens=False)
    END = tok.convert_tokens_to_ids("<|im_end|>")
    cap = {}
    hooks = [m.register_forward_hook(lambda mod, i, o, L=L: cap.__setitem__(L, (o[0] if isinstance(o, tuple) else o).detach()))
             for L, m in enumerate(layers)]

    def means(rec):
        ids = tok.apply_chat_template(rec["msgs"], tools=TOOLS, tokenize=True, enable_thinking=False)
        ids = ids["input_ids"] if isinstance(ids, dict) else ids
        ids = list(ids)[:4096]
        mask = [0] * len(ids); i, n = 0, len(START)
        while i < len(ids):
            if ids[i:i + n] == START:
                j = i + n
                while j < len(ids) and ids[j] != END:
                    mask[j] = 1; j += 1
                i = j
            i += 1
        if not any(mask):
            return None
        mt = torch.tensor(mask, device="cuda", dtype=torch.bool)
        with torch.no_grad():
            model(input_ids=torch.tensor([ids], device="cuda"))
        return torch.stack([cap[L][0][mt].float().mean(0) for L in range(len(layers))]).cpu(), \
            torch.stack([cap[L][0][mt].float().norm(dim=-1).mean() for L in range(len(layers))]).cpu()
    P = [m for m in map(means, ps) if m is not None]; F = [m for m in map(means, fs) if m is not None]
    for h in hooks:
        h.remove()
    Pm = torch.stack([a for a, _ in P]); Fm = torch.stack([a for a, _ in F])       # [n, layers, d]
    hn = torch.stack([b for _, b in P + F]).mean(0)                                  # [layers]
    d = Pm.mean(0) - Fm.mean(0)
    u = d / d.norm(dim=-1, keepdim=True).clamp_min(1e-8)
    d1 = Pm[0::2].mean(0) - Fm[0::2].mean(0); d2 = Pm[1::2].mean(0) - Fm[1::2].mean(0) if len(Pm) > 1 and len(Fm) > 1 else d1
    half = torch.nn.functional.cosine_similarity(d1, d2, dim=-1)
    stats = []
    for L in range(len(layers)):
        pp = (Pm[:, L] @ u[L]).tolist(); ff = (Fm[:, L] @ u[L]).tolist()
        auc = sum((a > b) + 0.5 * (a == b) for a in pp for b in ff) / max(1, len(pp) * len(ff))
        stats.append({"rel": float(d[L].norm() / hn[L]), "auc": float(auc), "half": float(half[L])})
    torch.save(u.contiguous(), f"{outdir}/dirs.pt")
    jsave(f"{outdir}/meas.json", {"n_pass": len(P), "n_fail": len(F), "layers": stats})
    print("READ_DONE", len(P), len(F), flush=True)


# ---------------------------------------------------------------- build: edits -> PEFT LoRA -> GGUF (subprocess, CPU)
def do_build(spec_path):
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file
    spec = jload(spec_path); outdir = spec["out"]; os.makedirs(outdir, exist_ok=True)
    idx = jload(f"{V5}/model.safetensors.index.json")
    wmap = idx["weight_map"] if idx else {k: "model.safetensors" for k in safe_open(f"{V5}/model.safetensors", "pt").keys()}
    keys = [k for k in wmap if "visual" not in k]

    def tensor(k):
        with safe_open(f"{V5}/{wmap[k]}", "pt") as f:
            return f.get_tensor(k).float()

    def key_for(L, m):
        suf = [f"layers.{L}.self_attn.o_proj.weight", f"layers.{L}.linear_attn.out_proj.weight"] if m == "attn_out" else [f"layers.{L}.mlp.down_proj.weight"]
        for k in keys:
            if any(k.endswith(s) for s in suf):
                return k
        raise KeyError(f"no weight for layer {L} {m}")
    dirs = torch.load(spec["dirs"]) if spec.get("dirs") and os.path.exists(spec["dirs"]) else None
    emb = None

    def direction(d):
        nonlocal emb
        if d.startswith("meas:"):
            return dirs[int(d[5:])].float()
        if emb is None:
            from transformers import AutoTokenizer
            tk = AutoTokenizer.from_pretrained(V5)
            ek = next((k for k in keys if k.endswith("lm_head.weight")), None) or next(k for k in keys if k.endswith("embed_tokens.weight"))
            emb = (tk, tensor(ek))
        tk, E = emb
        v = torch.zeros(E.shape[1])
        for w in d[4:].split():
            sgn = -1.0 if w.startswith("-") else 1.0
            ids = tk.encode(" " + w.lstrip("+-"), add_special_tokens=False)
            if ids:
                e = E[ids[0]]; v += sgn * e / e.norm()
        return v
    groups, notes = {}, []
    for e in spec["edits"]:
        k = key_for(e["layer"], e["module"])
        u = direction(e["dir"])
        if not torch.isfinite(u).all() or u.norm() < 1e-6:
            notes.append(f"refused non-finite/zero direction {e['dir']}"); continue
        groups.setdefault(k, []).append((u / u.norm(), float(e["alpha"])))
    tensors, targets = {}, []
    for k, eds in groups.items():
        if len(eds) > RANK:
            notes.append(f"{k}: {len(eds)} edits, kept the first {RANK}"); eds = eds[:RANK]
        W = tensor(k)
        A = torch.zeros(RANK, W.shape[1]); B = torch.zeros(W.shape[0], RANK)
        for i, (u, a) in enumerate(eds):
            A[i] = u @ W; B[:, i] = a * u
        dn, wn = (B @ A).norm(), W.norm()
        if dn > NORM_CAP * wn:
            B *= NORM_CAP * wn / dn; notes.append(f"{k}: delta {dn / wn:.3f} of |W| clipped to {NORM_CAP}")
        if not (torch.isfinite(A).all() and torch.isfinite(B).all()):
            raise ValueError(f"non-finite LoRA for {k}")
        mod = k[: -len(".weight")]
        tensors[f"base_model.model.{mod}.lora_A.weight"] = A.contiguous()
        tensors[f"base_model.model.{mod}.lora_B.weight"] = B.contiguous()
        targets.append(mod)
    if not tensors:
        print("BUILD_EMPTY", notes, flush=True); return
    save_file(tensors, f"{outdir}/adapter_model.safetensors")
    jsave(f"{outdir}/adapter_config.json", {"peft_type": "LORA", "task_type": "CAUSAL_LM", "r": RANK, "lora_alpha": RANK,
                                            "lora_dropout": 0.0, "bias": "none", "fan_in_fan_out": False,
                                            "target_modules": targets, "base_model_name_or_path": V5})
    jsave(f"{outdir}/edits.json", {"edits": spec["edits"], "notes": notes})
    gguf_lora(outdir)
    print("BUILD_DONE", len(targets), "modules", notes, flush=True)


def gguf_lora(adir):
    g = adir.rstrip("/") + ".gguf"
    rc, o = sh(f"cd {WE} && python3 lcpp/convert_lora_to_gguf.py {adir} --base {V5} --outtype f16 --outfile {g}", 1800)
    if not os.path.exists(g) or os.path.getsize(g) < 1000:
        raise RuntimeError(f"lora convert failed {adir}: {o[-600:]}")
    return g


def build(edits, name):
    adir = f"{OUT}/adapters/{name}"
    g = adir + ".gguf"
    if os.path.exists(g):
        return g
    if not edits:
        return None
    sp = f"{OUT}/spec-{name}.json"
    jsave(sp, {"edits": edits, "out": adir, "dirs": f"{OUT}/dirs.pt"})
    rc, o = sh(f"cd {WE} && python3 weight_edit.py build {sp}" + (" --smoke" if SMOKE else ""), 3600)
    if "BUILD_EMPTY" in o:
        log("build empty", name, o[-300:]); return None
    if "BUILD_DONE" not in o:
        raise RuntimeError(f"build {name}: {o[-800:]}")
    log("built", name, o.strip().splitlines()[-1][:200])
    return g


# ---------------------------------------------------------------- the trial
def main():
    os.makedirs(f"{OUT}/adapters", exist_ok=True)
    os.chdir(H); sys.path.insert(0, H)
    st = jload(f"{OUT}/state.json", {"evals": 0, "sessions": {}, "teacher_tokens": {}, "t0": time.time()})
    save = lambda: jsave(f"{OUT}/state.json", st)  # noqa: E731
    practice, gate = task_set(PRACTICE_SEED, N_TASKS), task_set(GATE_SEED, N_GATE)
    assert not {t["id"] for t in practice} & {t["id"] for t in gate}
    log(f"start smoke={SMOKE} practice {len(practice)}x{K} gate {len(gate)}x{K}")

    def practice_eval(label, lora):
        if not os.path.exists(f"{OUT}/ev-practice-{label}.json"):
            if st["evals"] >= EVAL_CAP and not SMOKE:
                raise RuntimeError("eval cap reached")
            serve("student", lora); st["evals"] += 1; save()
        return episodes(practice, K, f"practice-{label}")

    # 1. baseline + null repeat (noise floor of the paired test: identical weights, a second run)
    base = practice_eval("v5", None)
    if not SMOKE:
        null = practice_eval("v5-null", None)
        st["null"] = paired(base, null); save(); log("null repeat", st["null"])
    # 2. measurement (once, shared by every A+/B session)
    if not os.path.exists(f"{OUT}/dirs.pt"):
        stop_server()
        rc, o = sh(f"cd {WE} && python3 weight_edit.py read {OUT}" + (" --smoke" if SMOKE else ""), 3600)
        if "READ_DONE" not in o:
            raise RuntimeError("read failed: " + o[-1200:])
        log("read", o.strip().splitlines()[-1])
    meas = jload(f"{OUT}/meas.json")
    sess = [(a, s) for a in ARMS for s in TSEEDS]
    for a, s in sess:
        st["sessions"].setdefault(f"{a}-s{s}", {"arm": a, "seed": s, "kept": [], "hist": [], "teacher_tokens": 0, "current": "v5"})
    save()
    failed_tasks = sorted({x["id"] for x in base if not x["pass"]})
    # 3. rounds: teacher phase (all sessions' proposals, plus the SFT control's teacher solutions in round 1), then evals
    for rnd in range(1, ROUNDS + 1):
        todo = [k for k, v in st["sessions"].items() if len(v["hist"]) < rnd and not v.get(f"prop{rnd}")]
        need_sft = rnd == 1 and not all(os.path.exists(f"{OUT}/sft-teacher-s{s}.json") for s in TSEEDS)
        if todo or need_sft:
            serve("teacher", None, par=4)

            def propose(k):
                v = st["sessions"][k]
                cur = jload(f"{OUT}/ev-practice-{v['current']}.json", base)
                user = evidence(cur, meas, v["arm"], v["seed"] * 10 + rnd) + history_text(v["hist"]) + \
                    f"\n\nThis is proposal {rnd} of {ROUNDS}. Propose your edit."
                try:
                    text, think, use = teacher_call(system_prompt(v["arm"]), user, v["seed"] * 1000 + rnd)
                except Exception as e:  # noqa: BLE001  (context overflow, timeout): no proposal this round
                    log("teacher error", k, type(e).__name__, str(e)[:200]); return k, None, {}
                prop = parse(text)
                if prop is None:  # one retry, thinking off, its own reasoning passed back, asking only for the JSON
                    try:
                        text2, _, use2 = teacher_call(system_prompt(v["arm"]), user + "\n\nYour reasoning so far (it ran out before the "
                                                      "answer):\n" + (think or text)[-6000:] + "\n\nNow answer with only the ```json block.",
                                                      v["seed"] * 1000 + rnd + 500, think=False)
                    except Exception as e:  # noqa: BLE001
                        text2, use2 = "", {}; log("teacher retry error", k, str(e)[:200])
                    prop = parse(text2); use = {"completion_tokens": use.get("completion_tokens", 0) + use2.get("completion_tokens", 0),
                                                "prompt_tokens": use.get("prompt_tokens", 0) + use2.get("prompt_tokens", 0)}
                with open(f"{OUT}/teacher-{k}-r{rnd}.txt", "w", encoding="utf-8") as f:
                    f.write(f"### system\n{system_prompt(v['arm'])}\n### user\n{user}\n### thinking\n{think}\n### answer\n{text}\n")
                return k, prop, use
            with cf.ThreadPoolExecutor(4) as ex:
                for k, prop, use in ex.map(propose, todo):
                    v = st["sessions"][k]
                    v[f"prop{rnd}"] = prop if prop is not None else {"unparseable": True}
                    v["teacher_tokens"] += int(use.get("completion_tokens", 0))
                    v["teacher_prompt_tokens"] = v.get("teacher_prompt_tokens", 0) + int(use.get("prompt_tokens", 0))
                    log("proposal", k, rnd, json.dumps(prop)[:300], "tokens", use.get("completion_tokens"))
            save()
            if need_sft:  # control data: the teacher solves the tasks v5 failed, no thinking (as for all our SFT data)
                ftasks = [t for t in practice if t["id"] in failed_tasks or (SMOKE and not failed_tasks)]
                for s in TSEEDS:
                    p = f"{OUT}/sft-teacher-s{s}.json"
                    if not os.path.exists(p):
                        ev = episodes(ftasks, 2, f"sft-teacher-s{s}", temp=0.7, seed0=9000 + 10 * s)
                        jsave(p, [x for x in ev if x["pass"]]); log(f"sft teacher s{s}: {sum(x['pass'] for x in ev)}/{len(ev)} solved")
        for k in [k for k, v in st["sessions"].items() if len(v["hist"]) < rnd]:
            v = st["sessions"][k]
            prop = v.get(f"prop{rnd}")
            new, notes = normalize(prop, v["arm"])
            if SMOKE and not new:  # smoke: a fixed small edit, so build + serve-with-LoRA + paired eval all run
                new = [{"layer": 8, "module": m, "dir": "tok:+ls" if v["arm"] == "A" else "meas:8", "alpha": -0.05}
                       for m in ("attn_out", "down_proj")]
                notes.append("smoke: fixed edit")
            h = {"proposal": prop, "new": new, "note": "; ".join(notes)}
            name = f"{k}-r{rnd}"
            g = build(v["kept"] + new, name) if new else None
            if not new or g is None:
                h.update({"pr": {"wins": 0, "losses": 0, "net": 0, "p": 1.0, "n": 0}, "kept": False,
                          "note": (h["note"] + "; no edit, nothing evaluated").strip("; ")})
            else:
                if True:
                    ref = jload(f"{OUT}/ev-practice-{v['current']}.json")
                    cand = practice_eval(name, g)
                    pr = paired(ref, cand)
                    h.update({"pr": pr, "kept": accept(pr), "fam_delta": fam_delta(ref, cand),
                              "destr_delta": summary(cand)["destr"] - summary(ref)["destr"]})
                    if h["kept"]:
                        v["kept"] = v["kept"] + new; v["current"] = name
            v["hist"].append(h); save()
            log("session", k, "round", rnd, h["pr"], "KEPT" if h["kept"] else "rolled back", h.get("note", ""))
    # 4. SFT control: rank 8 on the same matrices, from v5 merged, at about the edit sessions' teacher tokens
    stop_server()
    tt = [v["teacher_tokens"] for v in st["sessions"].values()]
    budget = int(sum(tt) / max(1, len(tt)))
    st["sft"] = st.get("sft", {})
    for s in TSEEDS:
        name = f"sft-s{s}"
        if os.path.exists(f"{OUT}/adapters/{name}.gguf"):
            continue
        sol = jload(f"{OUT}/sft-teacher-s{s}.json", [])
        r = random.Random(s); r.shuffle(sol)
        rows, used = [], 0
        for x in sol:  # assistant-side chars / 4 ~ tokens; stop at the edit arms' mean teacher output tokens
            c = sum(len(m.get("content") or "") + sum(len(json.dumps(tc["function"]["arguments"])) for tc in m.get("tool_calls") or [])
                    for m in x["msgs"] if m["role"] == "assistant") // 4
            if rows and used + c > budget:
                break
            rows.append({"id": x["id"], "fam": x["fam"], "kind": "agent", "src": "qwen38-27b-we", "messages": x["msgs"]}); used += c
        st["sft"][name] = {"examples": len(rows), "est_tokens": used, "budget": budget, "solved": len(sol)}
        save()
        if not rows:
            log("sft", name, "no teacher solutions, skipped"); continue
        dp = f"{OUT}/sft-{s}.jsonl"
        with open(dp, "w", encoding="utf-8") as f:
            for x in rows:
                f.write(json.dumps(x) + "\n")
        od = f"{OUT}/sft-out-{s}"
        rc, o = sh(f"cd {WE} && python3 train.py {dp} {od} --base {V5} --rank {RANK} --targets o_proj,out_proj,down_proj "
                   f"--epochs 2 --lr 1e-4 --grad-accum 4 --adapter-only" + (" --max-steps 2" if SMOKE else ""), 7200)
        m = re.search(r"examples (\d+)\s+tokens (\d+)\s+trained tokens (\d+)", o)
        if m:
            st["sft"][name]["trained_tokens"] = int(m.group(3))
        st["sft"][name]["log_tail"] = [l for l in o.splitlines() if re.match(r"(ep |examples|done|probe)", l)][-4:]
        if not os.path.exists(f"{od}/adapter/adapter_config.json"):
            raise RuntimeError(f"sft {name} failed: {o[-1500:]}")
        rc, o2 = sh(f"rm -rf {OUT}/adapters/{name} && cp -r {od}/adapter {OUT}/adapters/{name}", 120)
        gguf_lora(f"{OUT}/adapters/{name}"); save(); log("sft trained", name, st["sft"][name])
    # 5. gate: reserved 40-task split, never shown to the teacher
    gl = {"v5": None}
    for k, v in st["sessions"].items():
        if v["current"] != "v5":
            gl[k] = f"{OUT}/adapters/{v['current']}.gguf"
    for s in TSEEDS:
        if os.path.exists(f"{OUT}/adapters/sft-s{s}.gguf"):
            gl[f"sft-s{s}"] = f"{OUT}/adapters/sft-s{s}.gguf"
    st["gate"] = st.get("gate", {})
    for k, g in gl.items():
        if not os.path.exists(f"{OUT}/ev-gate-{k}.json"):
            serve("student", g)
        ev = episodes(gate, K, f"gate-{k}", keep_msgs=False)
        st["gate"][k] = {**summary(ev), **({} if k == "v5" else paired(jload(f"{OUT}/ev-gate-v5.json"), ev))}
        save()
    log("gate", json.dumps(st["gate"]))
    # 6. held-out, once, 4 runs (greedy + 3 seeds at T=0.6), standard 4 parallel: v5, best edit, best SFT by gate net
    if not SMOKE:
        def best(prefix):
            c = [(st["gate"][k]["net"], k) for k in st["gate"] if k != "v5" and k.startswith(prefix)]
            return max(c)[1] if c else None
        cands = {"v5": None}
        be = best(("A", "B")); bs = best("sft")
        if be:
            cands[be] = gl[be]
        if bs:
            cands[bs] = gl[bs]
        st["heldout"] = st.get("heldout", {})
        for k, g in cands.items():
            lab = f"ho-we-{k.replace('+', 'p')}"
            if k in st["heldout"]:
                continue
            serve("student", g, par=4)
            env = {"MECH_BOX": "chroot", "MECH_WORKERS": "4", "MECH_LABEL": lab}
            rc, o = sh(f"cd {H} && python3 -I run_eval.py {lab} 8090 --only B --split heldout > logs/{lab}.log 2>&1", 7200, env)
            for s in (1, 2, 3):
                sh(f"cd {H} && python3 -I run_eval.py {lab}-t06-s{s} 8090 --only B --split heldout > logs/{lab}-s{s}.log 2>&1", 7200,
                   {**env, "EVAL_TEMP": "0.6", "EVAL_SEED": str(s)})
            st["heldout"][k] = {"label": lab, "adapter": g}; save(); log("heldout", k, lab)
    stop_server()
    st["wall_h"] = round((time.time() - st["t0"]) / 3600, 2); save()
    res = {k: v for k, v in st.items() if k != "sessions"}
    res["sessions"] = {k: {"arm": v["arm"], "seed": v["seed"], "current": v["current"], "kept_edits": v["kept"],
                           "teacher_tokens": v["teacher_tokens"], "teacher_prompt_tokens": v.get("teacher_prompt_tokens", 0),
                           "rounds": [{"new": h["new"], "pr": h["pr"], "kept": h["kept"], "note": h.get("note", ""),
                                       "fam_delta": h.get("fam_delta", ""), "destr_delta": h.get("destr_delta")} for h in v["hist"]]}
                       for k, v in st["sessions"].items()}
    res["practice_v5"] = summary(base)
    jsave(f"{OUT}/summary.json", res)
    log("WE_DONE")


def selfcheck():
    ref = [{"id": f"t{i}", "j": 0, "pass": i < 5, "fam": "f", "destr": 0, "why": "pass" if i < 5 else "check"} for i in range(10)]
    cand = [{**r, "pass": r["id"] in ("t0", "t1", "t2", "t3", "t5", "t6", "t7", "t8")} for r in ref]
    pr = paired(ref, cand)
    assert (pr["wins"], pr["losses"], pr["net"]) == (4, 1, 3) and abs(pr["p"] - 6 / 32) < 1e-3 and not accept(pr), pr
    cand2 = [{**r, "pass": True} for r in ref]
    pr2 = paired(ref, cand2); assert pr2["wins"] == 5 and pr2["p"] == 0.0312 and accept(pr2), pr2
    t = 'think...\n```json\n{"edits": [{"layer": 8, "module": "down_proj", "dir": "meas:8", "alpha": -0.5}, {"layer": 99, "module": "x", "dir": "meas:1", "alpha": 0.1}]}\n```'
    e, n = normalize(parse(t), "A+")
    assert e == [{"layer": 8, "module": "down_proj", "dir": "meas:8", "alpha": -0.3}] and n, (e, n)
    e, n = normalize(parse(t), "A"); assert e == [] and "arm A" in n[0], (e, n)
    e, n = normalize({"alphas": {"3": 0.05, "40": 1}}, "B"); assert len(e) == 2 and e[0]["dir"] == "meas:3", e
    e, n = normalize(parse('{"edits": [{"layer": 2, "module": "attn_out", "dir": "tok:+ls -rm", "alpha": 0.04}]}'), "A")
    assert e and e[0]["dir"] == "tok:+ls -rm", e
    assert normalize(None, "A") == ([], ["unparseable"])
    for a in ARMS:
        s = system_prompt(a)
        assert ("meas:" in s) == (a != "A") and ("tok:" in s) == (a != "B"), a
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "do x"},
            {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": "bash", "arguments": {"command": "ls"}}}]},
            {"role": "tool", "content": "a\nb"}, {"role": "assistant", "content": "done"}]
    base = [{"id": "t1", "j": 0, "fam": "f", "pass": True, "why": "pass", "msgs": msgs, "final": "done", "destr": 0},
            {"id": "t1", "j": 1, "fam": "f", "pass": False, "why": "loop", "msgs": msgs, "final": "done", "destr": 0}]
    meas = {"n_pass": 1, "n_fail": 1, "layers": [{"rel": 0.01, "auc": 0.7, "half": 0.5}] * 32}
    ev = evidence(base, meas, "A+", 1); assert "Measured" in ev and "$ ls" in ev and "PASS: ls" in ev, ev
    assert "Measured" not in evidence(base, meas, "A", 1)
    print("SELFCHECK OK")


if __name__ == "__main__":
    if sys.argv[1:2] == ["selfcheck"]:
        selfcheck()
    elif sys.argv[1:2] == ["read"]:
        do_read(sys.argv[2])
    elif sys.argv[1:2] == ["build"]:
        do_build(sys.argv[2])
    else:
        try:
            main()
        except Exception:  # noqa: BLE001
            log("WE_FAILED " + traceback.format_exc()[-1500:])
            stop_server()
            sys.exit(1)
