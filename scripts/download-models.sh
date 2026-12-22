#!/usr/bin/env bash
# Downloads the weights of all models in .env into HF_CACHE_DIR (before classes / overnight).
# Afterwards you can set HF_HUB_OFFLINE=1 – service startup then does not depend on Hugging Face.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -f .env ]] || { echo "No .env – copy .env.example or run first-start.sh" >&2; exit 1; }
source scripts/lib.sh

HF_CACHE_DIR=$(env_get HF_CACHE_DIR ./data/hf-cache)
VLLM_IMAGE=$(env_get VLLM_IMAGE vllm/vllm-openai:v0.11.0)
HF_TOKEN=$(env_get HF_TOKEN "")
mkdir -p "$HF_CACHE_DIR"
models=("$(env_get CODER_MODEL Qwen/Qwen3-Coder-30B-A3B-Instruct)" "$(env_get INSTRUCT_MODEL Qwen/Qwen3-32B)"
        "$(env_get LARGE_MODEL Qwen/Qwen2.5-72B-Instruct)" "$(env_get BIELIK_MODEL speakleash/Bielik-11B-v2.3-Instruct)"
        "$(env_get EMBED_MODEL BAAI/bge-m3)" "$(env_get RERANK_MODEL BAAI/bge-reranker-v2-m3)"
        "$(env_get SLOT_A_MODEL openai/gpt-oss-20b)" "$(env_get SLOT_B_MODEL Qwen/Qwen2.5-VL-32B-Instruct)")
for m in "${models[@]}"; do
  echo "==> $m"
  docker run --rm -e HF_TOKEN="$HF_TOKEN" -v "$(realpath "$HF_CACHE_DIR")":/root/.cache/huggingface \
    --entrypoint huggingface-cli "$VLLM_IMAGE" download "$m" --exclude "*.pth" "original/*"
done
du -sh "$HF_CACHE_DIR"
