# v5 LoRA adapter (DPO)

LoRA (rank 16, alpha 32) trained with DPO on 203 pass/fail pairs. Its base is not `Qwen/Qwen3.5-4B` itself but
`Qwen/Qwen3.5-4B` with `adapters/v3` merged in, which is why `base_model_name_or_path` in `adapter_config.json` names
a local directory (`v3-merged`). Merge `adapters/v3` into the base first, then apply this adapter. The released GGUF
files already contain both. See the [model card](../../README.md) and
[docs/TRAINING.md](https://github.com/PascalAI2024/ah-mechanic-eval/blob/main/docs/TRAINING.md).
