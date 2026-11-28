#!/bin/bash
# Sequential bake-off queue (one local harness run at a time). Baselines get greedy + 3 seeds; candidates a greedy + 1 seed screen.
cd "$(dirname "$0")/.."
run() { echo "=== $1 $(date -u +%T)"; SEEDS="$2" bash colab/bakeoff.sh "$1" "${@:3}" > "logs/bakeoff-$1.out" 2>&1; tail -c 400 "logs/bakeoff-$1.out"; echo; }
run ho-mechanic "1 2 3" mechanic
run ho-bonsai2-4b "1" hf prism-ml/Ternary-Bonsai-2-4B-gguf Ternary-Bonsai-2-4B-Q2_0.gguf
run ho-ornith15-9b "1" hf ornith-ai/Ornith-1.5-9B-GGUF Ornith-1.5-9B-Q8_0.gguf
run ho-granite42-8b "1" hf ibm-granite/granite-4.2-8b-GGUF granite-4.2-8b-Q8_0.gguf
run ho-minicpm5-2b "1" hf openbmb/MiniCPM5-2B-GGUF MiniCPM5-2B-Q8_0.gguf
run ho-inkling2-mini "1" hf ggml-org/Inkling-2-Mini-GGUF Inkling-2-Mini-IQ4_NL.gguf
echo QUEUE_DONE
