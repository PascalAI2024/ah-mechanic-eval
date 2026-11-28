"""LoRA SFT of Qwen3.5-4B on collected trajectories. Loss only on assistant tokens (after the empty think block).

usage: python train.py <data.jsonl> <out_dir> [--epochs 2] [--rank 16] [--lr 1e-4] [--max-len 4096] [--base <hf id or path>] [--4bit] [--max-steps N]
Run in a venv with requirements installed. Writes <out_dir>/adapter and <out_dir>/merged (bf16 safetensors).
"""
import json, math, os, random, sys, time

import unsloth  # noqa: F401  (patches transformers before import)
from unsloth import FastModel
import torch

# same schema as run_eval.TOOLS (kept inline so the file runs alone on Kaggle; test_train_tools.py pins equality)
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command on the machine and return its output.",
          "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "The bash command to run"}}, "required": ["command"]}}}]

arg = lambda k, d: type(d)(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else d  # noqa: E731
DATA, OUT = sys.argv[1], sys.argv[2]
EPOCHS, RANK, LR, MAXLEN = arg("--epochs", 2), arg("--rank", 16), arg("--lr", 1e-4), arg("--max-len", 4096)
BASE = arg("--base", "Qwen/Qwen3.5-4B")
GA = arg("--grad-accum", 8)
FOUR = "--4bit" in sys.argv
MAX_STEPS = arg("--max-steps", 0)
TARGETS = arg("--targets", "")  # e.g. "o_proj,out_proj,down_proj" (weight-edit SFT control); default: all attention + MLP

model, tok = FastModel.from_pretrained(BASE, max_seq_length=MAXLEN, load_in_4bit=FOUR, load_in_16bit=not FOUR,
                                       full_finetuning=False, dtype=None)
tok = getattr(tok, "tokenizer", tok)
model = FastModel.get_peft_model(model, r=RANK, lora_alpha=2 * RANK, lora_dropout=0.0, bias="none",
                                 finetune_vision_layers=False, finetune_language_layers=True,
                                 finetune_attention_modules=True, finetune_mlp_modules=True,
                                 use_gradient_checkpointing="unsloth", random_state=3407,
                                 **({"target_modules": TARGETS.split(",")} if TARGETS else {}))

START = tok.encode("<|im_start|>assistant\n<think>\n\n</think>\n\n", add_special_tokens=False)
END = tok.convert_tokens_to_ids("<|im_end|>")


def encode(msgs):
    ids = tok.apply_chat_template(msgs, tools=TOOLS, tokenize=True, enable_thinking=False)
    if isinstance(ids, dict):
        ids = ids["input_ids"]
    labels = [-100] * len(ids)
    i, n = 0, len(START)
    while i < len(ids):
        if ids[i:i + n] == START:
            j = i + n
            while j < len(ids) and ids[j] != END:
                labels[j] = ids[j]; j += 1
            if j < len(ids):
                labels[j] = ids[j]
            i = j
        i += 1
    return ids[:MAXLEN], labels[:MAXLEN]


rows = [json.loads(l) for l in open(DATA, encoding="utf-8")]
ex = [encode(r["messages"]) for r in rows]
ex = [e for e in ex if any(x != -100 for x in e[1])]
print(f"examples {len(ex)}  tokens {sum(len(e[0]) for e in ex)}  trained tokens {sum(sum(x != -100 for x in e[1]) for e in ex)}", flush=True)

params = [p for p in model.parameters() if p.requires_grad]
opt = torch.optim.AdamW(params, lr=LR, weight_decay=0.0, betas=(0.9, 0.999))
steps_total = math.ceil(len(ex) / GA) * EPOCHS
warm = max(1, int(0.05 * steps_total))
sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / warm) * 0.5 * (1 + math.cos(math.pi * min(1.0, s / steps_total))))
model.train()
t0, step = time.time(), 0
rnd = random.Random(0)
for ep in range(EPOCHS):
    order = list(range(len(ex))); rnd.shuffle(order)
    acc_loss, acc_n = 0.0, 0
    for k, idx in enumerate(order):
        ids, lab = ex[idx]
        inp = torch.tensor([ids], device="cuda"); lb = torch.tensor([lab], device="cuda")
        out = model(input_ids=inp, labels=lb)
        (out.loss / GA).backward()
        acc_loss += out.loss.item(); acc_n += 1
        if (k + 1) % GA == 0 or k == len(order) - 1:
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step(); sched.step(); opt.zero_grad(set_to_none=True); step += 1
            if MAX_STEPS and step >= MAX_STEPS:
                break
            if step % 10 == 0 or step == 1:
                el = time.time() - t0
                print(f"ep {ep} step {step}/{steps_total} loss {acc_loss / acc_n:.4f} lr {sched.get_last_lr()[0]:.2e} "
                      f"elapsed {el / 60:.1f}m eta {el / step * (steps_total - step) / 60:.1f}m mem {torch.cuda.max_memory_allocated() / 2**30:.1f}G", flush=True)
                acc_loss, acc_n = 0.0, 0
    if MAX_STEPS and step >= MAX_STEPS:
        print(f"probe: {step} steps in {(time.time() - t0) / 60:.1f} min, {(time.time() - t0) / step:.1f} s/step", flush=True)
        if "--no-save" in sys.argv:
            sys.exit(0)
        break  # a smoke run goes on through the saves below: they are part of what it tests
os.makedirs(OUT, exist_ok=True)
model.save_pretrained(os.path.join(OUT, "adapter")); tok.save_pretrained(os.path.join(OUT, "adapter"))
if "--adapter-only" not in sys.argv:  # the weight-edit SFT control is served as a LoRA on v5, no merged copy needed
    model.save_pretrained_merged(os.path.join(OUT, "merged"), tok, save_method="merged_16bit")
print(f"done in {(time.time() - t0) / 60:.1f} min", flush=True)
