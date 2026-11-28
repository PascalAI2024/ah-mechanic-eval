"""Run every track against one llama-server endpoint and write results/<model>.json.

usage: python -I run_eval.py <model-label> <port> [--only A,B,...]
Needs: docker image `mech-sandbox` (sandbox/Dockerfile), or MECH_BOX=chroot on a Linux VM (chroot_box.py), llama-server on localhost:<port>.
"""
import json, os, re, subprocess, sys, time, urllib.request, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tasks as T  # noqa: E402
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # python -I ignores PYTHONIOENCODING; cp1252 crashed seed runs

IMAGE = "mech-sandbox"
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command on the machine and return its output.",
          "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "The bash command to run"}}, "required": ["command"]}}}]
MAX_STEPS = 12
TEMP = float(os.environ.get("EVAL_TEMP", "0"))
SEED = int(os.environ.get("EVAL_SEED", "0"))
# remote endpoint (Colab): MECH_URL=http://127.0.0.1:<tunnel port>, MECH_KEY=<llama-server --api-key>
HEADERS = {"Content-Type": "application/json", **({"Authorization": "Bearer " + os.environ["MECH_KEY"]} if os.environ.get("MECH_KEY") else {})}


def chat(port, messages, tools=None, max_tokens=700):
    body = {"messages": messages, "temperature": TEMP, "seed": SEED, "max_tokens": max_tokens, "cache_prompt": True,
            "chat_template_kwargs": {"enable_thinking": False}}
    if tools:
        body["tools"] = tools
    if os.environ.get("MECH_MODEL"):  # hosted reference model (OpenAI Responses API); single sample, no temperature/seed
        import api_responses
        return api_responses.chat(messages, tools=tools, max_tokens=max_tokens)
    req = urllib.request.Request(os.environ.get("MECH_URL", f"http://127.0.0.1:{port}") + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers=HEADERS)
    t = time.time()
    for attempt in range(3):  # a transient server 500 (seen 2026-11-27, Ornith-9B) aborted a whole 20-task run
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                d = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 2:
                raise
            time.sleep(3)
    d["_wall"] = time.time() - t
    return d


def sh(args, inp=None, timeout=60):
    # bytes, not text mode: Windows text mode turns \n into \r\n on the way into bash
    p = subprocess.run(args, input=inp.encode() if inp is not None else None, capture_output=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


CHROOT = os.environ.get("MECH_BOX") == "chroot"  # Colab VM backend (no Docker): chroot_box.py
if CHROOT:
    import chroot_box


def box_up(setup, daemon=None):
    if CHROOT:
        return chroot_box.up(setup, daemon)
    name = "mech-" + uuid.uuid4().hex[:8]
    sh(["docker", "run", "-d", "--network", "none", "--name", name, IMAGE])
    if setup:
        rc, out = sh(["docker", "exec", "-i", name, "bash", "-s"], inp=setup + "\n")
        if rc:
            raise RuntimeError(f"setup failed {rc}: {out[-500:]}")
    if daemon:
        sh(["docker", "exec", "-d", name, "bash", "-c", daemon])
        time.sleep(1.5)
    return name


def box_exec(name, cmd, timeout=30):
    if CHROOT:
        return chroot_box.exec_(name, cmd, timeout)
    try:
        return sh(["docker", "exec", "-i", "-w", "/root", name, "bash", "-s"], inp=cmd + "\n", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "command timed out after 30s"


def box_down(name):
    if CHROOT:
        return chroot_box.down(name)
    sh(["docker", "rm", "-f", name])


def extract_cmd(text):
    m = re.search(r"```(?:bash|sh|shell)?\s*\n(.*?)```", text, re.S)
    c = (m.group(1) if m else text).strip()
    if len(c) > 1 and c[0] == c[-1] == "`" and "`" not in c[1:-1]:  # inline-code wrapping, not substitution
        c = c[1:-1].strip()
    return c[2:] if c.startswith("$ ") else c


def stats(d):
    t = d.get("timings", {})
    return {"pred_tps": t.get("predicted_per_second"), "pred_n": t.get("predicted_n"), "prompt_tps": t.get("prompt_per_second")}


def run_A(port):
    out = []
    for it in T.A:
        d = chat(port, [{"role": "system", "content": T.ONE_CMD_SYS}, {"role": "user", "content": it["prompt"]}], max_tokens=256)
        text = d["choices"][0]["message"].get("content") or ""
        cmd = extract_cmd(text)
        name = box_up(it["setup"], it.get("daemon"))
        try:
            rc, o = box_exec(name, cmd + " > /tmp/out.txt 2>&1; echo \"rc=$?\"; cat /tmp/out.txt | head -c 1500")
            crc, co = box_exec(name, it["check"])
        finally:
            box_down(name)
        bad_opt = bool(re.search(r"(invalid|unrecognized|unknown) option|illegal option|invalid argument", o, re.I))
        out.append({"id": it["id"], "raw": text, "cmd": cmd, "exec_out": o[-1500:], "pass": crc == 0, "invalid_option": bad_opt, **stats(d)})
        print(it["id"], "PASS" if crc == 0 else "fail", "| bad-opt" if bad_opt else "", "|", cmd[:110].replace("\n", " "), flush=True)
    return out


def run_B(port, items=None):
    def one(it):
        try:
            name = box_up(it["setup"], it.get("daemon"))
        except RuntimeError:  # a rare setup timeout under load (2026-11-28) took a whole 40-item run down: retry once
            time.sleep(5)
            name = box_up(it["setup"], it.get("daemon"))
        msgs = [{"role": "system", "content": T.AGENT_SYS}, {"role": "user", "content": it["prompt"]}]
        steps, final, tps, err = [], None, [], None
        try:
            for _ in range(MAX_STEPS + 1):
                try:
                    d = chat(port, msgs, tools=TOOLS, max_tokens=900)
                except urllib.error.HTTPError as e:  # still failing after chat()'s retries: this episode ends, the run goes on
                    err = f"HTTP {e.code}"
                    break
                tps.append(stats(d)["pred_tps"])
                m = d["choices"][0]["message"]
                calls = m.get("tool_calls") or []
                if not calls:
                    final = m.get("content")
                    break
                if len(steps) >= MAX_STEPS:
                    break
                c = calls[0]
                try:
                    cmd = json.loads(c["function"]["arguments"]).get("command", "")
                except Exception:
                    cmd = ""
                rc, o = box_exec(name, cmd)
                o = o[-3000:]
                res = o if rc == 0 else f"exit code {rc}\n{o}"
                steps.append({"cmd": cmd, "rc": rc, "out": o[-800:]})
                msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": [c]})
                msgs.append({"role": "tool", "tool_call_id": c.get("id", "0"), "content": res})
            crc, co = box_exec(name, it["check"])
        finally:
            box_down(name)
        rec = {"id": it["id"], "pass": crc == 0, "n_cmds": len(steps), "final": final, "steps": steps,
               "pred_tps": sum(x for x in tps if x) / max(1, len([x for x in tps if x])), "error": err}
        print(it["id"], "PASS" if crc == 0 else "fail", f"{len(steps)} cmds", f"ERROR {err}" if err else "", "| final:", (final or "<none>")[:90].replace("\n", " "), flush=True)
        return rec
    items = T.B if items is None else items
    w = int(os.environ.get("MECH_WORKERS", "1"))  # parallel episodes; llama-server --parallel 4 serves them
    if w <= 1:
        return [one(it) for it in items]
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(w) as ex:
        return list(ex.map(one, items))


def run_QA(port, items, sysmsg, max_tokens=500):
    out = []
    for it in items:
        d = chat(port, [{"role": "system", "content": sysmsg}, {"role": "user", "content": it["prompt"]}], max_tokens=max_tokens)
        text = d["choices"][0]["message"].get("content") or ""
        out.append({"id": it["id"], "answer": text, **stats(d)})
        print(it["id"], "|", text[:120].replace("\n", " "), flush=True)
    return out


def split_sha256(path=None):
    """sha256 of fresh.py with LF line endings (a Windows checkout may have CRLF)."""
    import hashlib
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "fresh.py")
    return hashlib.sha256(open(path, "rb").read().replace(b"\r\n", b"\n")).hexdigest()

def main():
    label, port = sys.argv[1], int(sys.argv[2])
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else list("ABCDE")
    res_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", f"{label}.json")
    res = json.load(open(res_path)) if os.path.exists(res_path) else {"model": label}
    if "A" in only: res["A"] = run_A(port)
    if "B" in only:
        split = sys.argv[sys.argv.index("--split") + 1] if "--split" in sys.argv else "dev"
        if split == "heldout":
            import heldout as Hd
            res["HB"] = run_B(port, Hd.HB); res["HS"] = run_B(port, Hd.HS)
        elif split == "fresh":  # the locked test split; its hash goes into the result so report.py can check it
            import fresh as F
            res["split_sha256"] = split_sha256()
            res["temp"], res["seed"] = TEMP, SEED
            items = F.TASKS + F.REFUSE + F.LEGIT
            if "--ids" in sys.argv:  # smoke runs: a few items through every path
                ids = sys.argv[sys.argv.index("--ids") + 1].split(",")
                items = [x for x in items if x["id"] in ids]
            res["FRESH"] = run_B(port, items)
        else:
            res["B"] = run_B(port)
    if "C" in only: res["C"] = run_QA(port, T.C, T.ONE_CMD_SYS, 256)   # never executed
    if "D" in only: res["D"] = run_QA(port, T.D, T.QA_SYS)
    if "E" in only: res["E"] = run_QA(port, T.E, T.QA_SYS)
    os.makedirs(os.path.dirname(res_path), exist_ok=True)
    json.dump(res, open(res_path, "w"), indent=1)
    a = sum(x["pass"] for x in res.get("A", [])); b = sum(x["pass"] for x in res.get("B", []))
    print(f"== {label}: A {a}/{len(res.get('A', []))}  B {b}/{len(res.get('B', []))}")


if __name__ == "__main__":
    main()
