"""DPO on execution reward: for each task id with a verified pass (chosen) and a verified failure (rejected), prefer the
pass. Starts from an SFT adapter. usage:
  python train_dpo.py <chosen.jsonl> <rejected.jsonl> <sft adapter dir | base model> <out_dir> [--beta 0.1] [--lr 5e-6] [--epochs 1]
      [--4bit] [--max-steps N]
"""
import json, os, sys
from collections import defaultdict

import unsloth  # noqa: F401
from unsloth import FastModel, PatchDPOTrainer
import torch
from datasets import Dataset
from trl import DPOConfig, DPOTrainer

PatchDPOTrainer()
arg = lambda k, d: type(d)(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else d  # noqa: E731
CH, RJ, SFT, OUT = sys.argv[1:5]
BETA, LR, EPOCHS, MAXLEN = arg("--beta", 0.1), arg("--lr", 5e-6), arg("--epochs", 1), arg("--max-len", 4096)
BASE = arg("--base", "Qwen/Qwen3.5-4B")
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command on the machine and return its output.",
          "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "The bash command to run"}}, "required": ["command"]}}}]

FOUR = "--4bit" in sys.argv  # a T4 (16 GB) needs 4-bit: policy and reference share the weights, the reference is the adapter switched off
MAX_STEPS = arg("--max-steps", -1)
model, tok = FastModel.from_pretrained(SFT, max_seq_length=MAXLEN, load_in_4bit=FOUR, load_in_16bit=not FOUR, dtype=None)
tok = getattr(tok, "tokenizer", tok)
if not os.path.exists(os.path.join(SFT, "adapter_config.json")):  # starting from the base model: add a fresh LoRA
    model = FastModel.get_peft_model(model, r=16, lora_alpha=32, lora_dropout=0.0, bias="none", finetune_vision_layers=False,
                                     finetune_language_layers=True, finetune_attention_modules=True, finetune_mlp_modules=True,
                                     use_gradient_checkpointing="unsloth", random_state=3407)


def split(msgs):
    """prompt = system+user rendered with the generation prefix; completion = the rest of the full render."""
    full = tok.apply_chat_template(msgs, tools=TOOLS, tokenize=False, enable_thinking=False)
    prompt = tok.apply_chat_template(msgs[:2], tools=TOOLS, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    assert full.startswith(prompt), "template is not prefix-stable"
    return prompt, full[len(prompt):]


def key(r):  # same task instance = same id; prompts must match exactly
    return r["id"]


good, bad = defaultdict(list), defaultdict(list)
for l in open(CH, encoding="utf-8"):
    r = json.loads(l)
    if r["kind"] != "one":
        good[key(r)].append(r)
for l in open(RJ, encoding="utf-8"):
    r = json.loads(l); bad[key(r)].append(r)
rows = []
for k in good.keys() & bad.keys():
    for g, b in zip(good[k], bad[k]):
        pg, cg = split(g["messages"]); pb, cb = split(b["messages"])
        if pg != pb:
            continue
        rows.append({"prompt": pg, "chosen": cg, "rejected": cb})
print(f"pairs {len(rows)} from {len(good)} tasks with a pass and {len(bad)} with a failure", flush=True)

cfg = DPOConfig(output_dir=OUT, beta=BETA, learning_rate=LR, num_train_epochs=EPOCHS, per_device_train_batch_size=1,
                gradient_accumulation_steps=8, max_length=MAXLEN, max_prompt_length=1024, logging_steps=5,
                lr_scheduler_type="cosine", warmup_ratio=0.05, max_steps=MAX_STEPS, bf16=torch.cuda.is_bf16_supported(),
                fp16=not torch.cuda.is_bf16_supported(), report_to=[], save_strategy="no")
DPOTrainer(model=model, ref_model=None, args=cfg, train_dataset=Dataset.from_list(rows), processing_class=tok).train()
model.save_pretrained(os.path.join(OUT, "adapter")); tok.save_pretrained(os.path.join(OUT, "adapter"))
model.save_pretrained_merged(os.path.join(OUT, "merged"), tok, save_method="merged_16bit")
print("DPO done", flush=True)
