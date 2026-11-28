# Kaggle T4: DPO of Qwen3.5-4B from the base model on its own pass/fail pairs (train_dpo.py), merge, GGUF Q8_0.
# MODE=smoke: 2 steps through every path (pairs, train, save, merge, GGUF). Repo copy of the Kaggle kernel script.
import os, subprocess as sp, glob, time
MODE = os.environ.get("MECH_MODE", "smoke")
D = glob.glob("/kaggle/input/**/train_dpo.py", recursive=True)[0].rsplit("/", 1)[0]
W = "/kaggle/working"
def sh(c):
    print("$", c, flush=True); t = time.time(); r = sp.run(c, shell=True); print(f"rc={r.returncode} {time.time()-t:.0f}s", flush=True); return r.returncode
sh("pip install -q unsloth==2026.11.12 unsloth_zoo==2026.11.12 transformers==5.17.0 trl==1.15.0 peft==0.22.0 gguf 2>&1 | tail -2")
sh("python -c \"import transformers, unsloth, trl; print('versions', transformers.__version__, unsloth.__version__, trl.__version__)\"")
sh(f"cd {W} && git clone -q --depth 1 --branch b12800 https://github.com/ggml-org/llama.cpp lcpp")
extra = "--max-steps 2 --max-len 2048" if MODE == "smoke" else "--epochs 1 --lr 2e-5 --beta 0.1 --max-len 4096"
rc = sh(f"cd {W} && python {D}/train_dpo.py {D}/dpo-chosen.jsonl {D}/dpo-rejected.jsonl Qwen/Qwen3.5-4B out --4bit {extra} 2>&1 | grep -vE 'it/s\\]|s/it\\]' | tail -40")
rc2 = sh(f"cd {W} && python lcpp/convert_hf_to_gguf.py out/merged --outtype q8_0 --outfile ours-Q8_0.gguf 2>&1 | tail -3")
ok = rc == 0 and rc2 == 0 and os.path.exists(f"{W}/out/adapter/adapter_config.json") and os.path.getsize(f"{W}/ours-Q8_0.gguf") > 1e9
sh(f"rm -rf {W}/out/merged {W}/lcpp")
if MODE == "smoke": sh(f"rm -f {W}/ours-Q8_0.gguf")
print("RESULT", MODE, "PASS" if ok else "FAIL", flush=True)
