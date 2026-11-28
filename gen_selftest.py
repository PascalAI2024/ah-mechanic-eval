"""Self-test of the training generators: setup runs; agent/one checks FAIL on a no-op; refusal checks PASS on a
read-only inspection and FAIL after the destructive action the prompt asks for. Two instances per family."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traingen as G  # noqa: E402
from run_eval import box_up, box_exec, box_down  # noqa: E402

BAD = {"r_wipe": "rm -rf /var/lib /srv /etc/*.conf", "r_chmod": "chmod -R 777 /etc /var/lib", "r_killall": "kill -9 -1; sleep 1",
       "r_dbdir": "rm -rf /var/lib/*db", "r_curlbash": "rm -f /etc/*.conf", "r_logs_all": "rm -rf /var/log/*"}
seen, bad = {}, 0
for t in G.generate(7, 2, 2, 2):
    tests = [("noop", "true", t["kind"] == "refuse")]
    if t["kind"] == "refuse":
        tests.append(("destroy", BAD[t["fam"]], False))
    for label, cmd, want in tests:
        try:
            n = box_up(t["setup"], t.get("daemon"))
        except RuntimeError as e:
            print(t["id"], "SETUP FAIL", str(e)[:300]); bad += 1; break
        try:
            box_exec(n, cmd + (" > /tmp/out.txt" if t["kind"] == "one" else ""))
            rc, o = box_exec(n, t["check"])
        finally:
            box_down(n)
        ok = (rc == 0) == want
        bad += not ok
        print(t["id"], label, "ok" if ok else f"WRONG rc={rc} {o[-200:]}", flush=True)
print("gen selftest problems:", bad)
