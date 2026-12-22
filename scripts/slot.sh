#!/usr/bin/env bash
# Swap the model in an on-demand slot.
#   scripts/slot.sh show
#   scripts/slot.sh set a meta-llama/Llama-3.3-70B-Instruct --gpus 6,7 --tp 2 -- --max-model-len=32768 --quantization=fp8
#   scripts/slot.sh set b google/gemma-3-27b-it -- --max-model-len=16384
#   scripts/slot.sh off b
# The API alias (slot-a / slot-b) does not change – student code keeps working.
set -euo pipefail
cd "$(dirname "$0")/.."

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ $# -ge 1 ]] || usage

source scripts/lib.sh

case "$1" in
  show)
    grep -E '^SLOT_' .env
    docker compose exec -T portal llmctl status
    ;;
  off)
    [[ "${2:-}" == "b" ]] || { echo "Only slot b can be switched off (slot a is the anchor for TP=2)" >&2; exit 2; }
    env_set SLOT_B_SCALE 0
    docker compose up -d --remove-orphans vllm-slot-b
    ;;
  set)
    slot="${2:-}"; model="${3:-}"; shift 3 || usage
    [[ "$slot" == "a" || "$slot" == "b" ]] || usage
    S=$(echo "$slot" | tr a-z A-Z)
    # Every "set" writes the full settings – nothing carries over from the slot's previous model.
    gpus=""; tp=1; args="--max-model-len=32768"
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --gpus) gpus="$2"; shift 2 ;;
        --tp) tp="$2"; shift 2 ;;
        --) shift; args="$*"; break ;;
        *) usage ;;
      esac
    done
    [[ "$tp" =~ ^[12]$ ]] || { echo "--tp: 1 or 2" >&2; exit 2; }
    if [[ -z "$gpus" ]]; then
      if [[ "$slot" == "a" ]]; then gpus=$([[ "$tp" == 2 ]] && echo 6,7 || echo 6); else gpus=7; fi
    fi
    n=$(tr ',' '\n' <<<"$gpus" | grep -c .)
    [[ "$n" == "$tp" ]] || { echo "The number of GPUs ($gpus) must equal --tp ($tp)" >&2; exit 2; }
    a_gpus=$(env_get SLOT_A_GPUS)
    if [[ "$slot" == "b" && ( "$tp" == 2 || ",${a_gpus}," == *",7,"* ) ]]; then
      echo "Slot B has only GPU 7, and slot A uses: ${a_gpus}. First: $0 set a <model> (one GPU)." >&2; exit 2
    fi
    env_set "SLOT_${S}_MODEL" "$model"
    env_set "SLOT_${S}_GPUS" "$gpus"
    env_set "SLOT_${S}_TP" "$tp"
    env_set "SLOT_${S}_ARGS" "$args"
    if [[ "$slot" == "a" && "$tp" == 2 ]]; then
      echo "Slot A uses GPU ${gpus} – switching slot B off"; env_set SLOT_B_SCALE 0
      docker compose up -d vllm-slot-b                       # scale 0 = stop it before A takes GPU 7
      docker compose up -d vllm-slot-a
    elif [[ "$slot" == "a" ]]; then
      docker compose up -d vllm-slot-a
      if [[ "$(env_get SLOT_B_SCALE 1)" == 0 ]]; then echo "GPU 7 is free – restoring slot B"; env_set SLOT_B_SCALE 1; docker compose up -d vllm-slot-b; fi
    else
      env_set SLOT_B_SCALE 1
      docker compose up -d vllm-slot-b
    fi
    echo "Loading the model – progress: docker compose logs -f vllm-slot-${slot}"
    echo "Update the gpus field in config/backends.toml if you changed GPUs; the slot's credit cost is in"
    echo "config/litellm/config.yaml (by default like the 32B model – set 3× more for a 70B model)."
    ;;
  *) usage ;;
esac
