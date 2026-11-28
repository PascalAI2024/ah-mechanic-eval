# v3 LoRA adapter (SFT)

LoRA (rank 16, alpha 32) on `Qwen/Qwen3.5-4B`, trained with supervised fine-tuning on 1,958 verified agent
trajectories. It is the first of two stages of the released model; `adapters/v5dpo` is trained on top of this
adapter merged into the base. See the [model card](../../README.md) and
[docs/TRAINING.md](https://github.com/PascalAI2024/ah-mechanic-eval/blob/main/docs/TRAINING.md).
