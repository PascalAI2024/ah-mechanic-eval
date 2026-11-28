#!/bin/bash
# Teacher screen (greedy only): picks the trajectory teacher. Both are open weights with no output restriction.
cd "$(dirname "$0")/.."
run() { S=""; [ "$1" = ho-base-seeds ] && S="1 2 3"; echo "=== $1 $(date -u +%T)"; SEEDS="$S" bash colab/bakeoff.sh "$1" "${@:2}" > "logs/bakeoff-$1.out" 2>&1; tail -c 400 "logs/bakeoff-$1.out"; echo; }
run ho-base-seeds base
run ho-teacher-qwen38-27b hf unsloth/Qwen3.8-27B-GGUF Qwen3.8-27B-UD-Q4_K_M.gguf
run ho-teacher-ornith15-35b hf ornith-ai/Ornith-1.5-35B-A3B-GGUF Ornith-1.5-35B-Q4_K_M.gguf
echo TEACHER_DONE
