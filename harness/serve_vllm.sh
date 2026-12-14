#!/bin/bash
# Serve an open model for calibration on a single 16 GB GPU (e.g. Colab T4). Usage: bash serve_vllm.sh [model_dir]   (first start compiles CUDA graphs: a few minutes)
MODEL=${1:-/content/models/qwen3-8b-awq}
nohup vllm serve "$MODEL" --served-model-name local --dtype half --max-model-len 32768 \
  --gpu-memory-utilization 0.92 --max-num-seqs 8 \
  --enable-auto-tool-choice --tool-call-parser hermes --host 127.0.0.1 --port 8011 > /content/vllm.log 2>&1 &
for i in $(seq 1 120); do
  if curl -sf 127.0.0.1:8011/health > /dev/null 2>&1; then echo SERVER_OK; exit 0; fi
  sleep 5
done
echo SERVER_FAIL; tail -30 /content/vllm.log
