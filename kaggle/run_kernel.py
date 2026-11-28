# Kaggle kernel entry: installs the stack, runs train.py from the private dataset, leaves results in /kaggle/working.
import glob, os, shutil, subprocess, sys
ARGS = os.environ.get("MECH_ARGS") or open(glob.glob("/kaggle/input/**/args.txt", recursive=True)[0]).read().split()
def sh(c):
    print("+", c, flush=True); r = subprocess.run(c, shell=True); print("rc", r.returncode, flush=True); return r.returncode
sh("nvidia-smi --query-gpu=name,memory.total --format=csv")
sh("pip install -q unsloth unsloth_zoo flash-linear-attention 2>&1 | tail -3")
src = os.path.dirname(glob.glob("/kaggle/input/**/train.py", recursive=True)[0])
data = glob.glob("/kaggle/input/**/train.jsonl", recursive=True)[0]
shutil.copy(os.path.join(src, "train.py"), "/kaggle/working/train.py")
rc = sh(f"cd /kaggle/working && python train.py {data} /kaggle/working/out {' '.join(ARGS)} 2>&1 | tee /kaggle/working/train.log")
sh("python -c \"import torch,transformers;print(torch.__version__, transformers.__version__)\"")
sh("rm -rf /kaggle/working/out/merged/.cache; du -sh /kaggle/working/out/* 2>/dev/null")
