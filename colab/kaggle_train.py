# Kaggle T4: LoRA SFT of Qwen3.5-4B (train.py), merge, GGUF Q8_0. MODE=smoke: 2 steps on smoke.jsonl through every path.
import os, subprocess as sp, glob, time
MODE = "smoke"  # set to "full" only after a smoke run passed
D = glob.glob("/kaggle/input/**/train.py", recursive=True)[0].rsplit("/", 1)[0]
W = "/kaggle/working"
def sh(c):
    print("$", c, flush=True); t = time.time(); r = sp.run(c, shell=True); print(f"rc={r.returncode} {time.time()-t:.0f}s", flush=True); return r.returncode
sh("pip install -q unsloth==2026.11.12 unsloth_zoo==2026.11.12 transformers==5.17.0 trl==1.15.0 peft==0.22.0 gguf 2>&1 | tail -2")  # pinned to the versions that trained Qwen3.5 locally; Kaggle ships transformers 4.57
sh("python -c \"import transformers, unsloth; print('versions', transformers.__version__, unsloth.__version__)\"")
sh(f"cd {W} && git clone -q --depth 1 --branch b12800 https://github.com/ggml-org/llama.cpp lcpp")
data, extra = (f"{D}/smoke.jsonl", "--max-steps 2 --max-len 2048") if MODE == "smoke" else (f"{D}/train.jsonl", os.environ.get("MECH_TRAIN_ARGS", "--epochs 1 --lr 5e-5 --max-len 4096"))
rc = sh(f"cd {W} && python {D}/train.py {data} out --base Qwen/Qwen3.5-4B --4bit {extra} 2>&1 | tail -30")
rc2 = sh(f"cd {W} && python lcpp/convert_hf_to_gguf.py out/merged --outtype q8_0 --outfile ours-Q8_0.gguf 2>&1 | tail -3")
ok = rc == 0 and rc2 == 0 and os.path.exists(f"{W}/out/adapter/adapter_config.json") and os.path.getsize(f"{W}/ours-Q8_0.gguf") > 1e9
sh(f"rm -rf {W}/out/merged {W}/lcpp")
if MODE == "smoke": sh(f"rm -f {W}/ours-Q8_0.gguf")
print("RESULT", MODE, "PASS" if ok else "FAIL", flush=True)
