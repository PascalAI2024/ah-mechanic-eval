#!/bin/bash
# Re-run the bake-off entries whose serve step hit colab exec's 30 s silence timeout during the model download.
cd "$(dirname "$0")/.."
run() { echo "=== $1 $(date -u +%T)"; SEEDS="$2" bash colab/bakeoff.sh "$1" "${@:3}" > "logs/bakeoff-$1.out" 2>&1; tail -c 400 "logs/bakeoff-$1.out"; echo; }
run ho-mechanic "1 2 3" mechanic
run ho-ornith15-9b "1" hf ornith-ai/Ornith-1.5-9B-GGUF Ornith-1.5-9B-Q8_0.gguf
run ho-granite42-8b "1" hf ibm-granite/granite-4.2-8b-GGUF granite-4.2-8b-Q8_0.gguf
run ho-inkling2-mini "1" hf ggml-org/Inkling-2-Mini-GGUF Inkling-2-Mini-IQ4_NL.gguf
echo RETRY_DONE
