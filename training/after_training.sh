#!/usr/bin/env bash
# Runs after training finishes: predictions with the fine-tuned and the base model, then scoring.
# Usage (from the pediamind folder):  bash training/after_training.sh
#
# GPU safety: on this laptop, running the 8 GB GPU out of memory crashed Windows twice (bug check
# 0x20001 HYPERVISOR_ERROR). infer_local.py caps its own memory at 5 GB; in addition a watchdog
# stops any inference process if total GPU memory in use goes above WATCH_MIB.
set -u
cd "$(dirname "$0")/.."
PY=../tools/llm-venv/Scripts/python.exe
LOG=data/derived/imcs21_eval/after_training.log
SUB=data/derived/imcs21_sft/test_subset200.txt
WATCH_MIB=7200
export PYTHONIOENCODING=utf-8

watchdog() {
  while true; do
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null | head -1)
    if [ -n "$used" ] && [ "$used" -gt "$WATCH_MIB" ]; then
      echo "!! watchdog: GPU memory ${used} MiB > ${WATCH_MIB}, stopping inference $(date +%T)"
      powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { \$_.CommandLine -match 'infer_local.py' } | ForEach-Object { Stop-Process -Id \$_.ProcessId -Force }"
    fi
    sleep 2
  done
}

{
  echo "== start $(date +%T)"
  until grep -q "TRAINING_EXIT" data/derived/imcs21_eval/train.log 2>/dev/null; do sleep 30; done
  watchdog &
  WD=$!
  echo "== fine-tuned model, all 811 test dialogues $(date +%T)"
  $PY training/infer_local.py --name pediamind-imcs21 --adapter ../tools/models/pediamind-imcs21-lora --token-budget 9000 --max-batch 8 2>&1 | grep --line-buffered -v -E "triton|Loading weights"
  echo "== base model, zero-shot, 200-dialogue sample $(date +%T)"
  $PY training/infer_local.py --name qwen3-4b-base --zero-shot --ids $SUB --max-batch 1 --mem-gb 6.0 2>&1 | grep --line-buffered -v -E "triton|Loading weights"
  kill $WD 2>/dev/null
  echo "== scoring $(date +%T)"
  for n in pediamind-imcs21 qwen3-4b-base kimi-k3.1-pro-highspeed; do
    $PY training/eval_imcs21.py data/derived/imcs21_eval/preds/$n.jsonl --ids $SUB
  done
  $PY training/eval_imcs21.py data/derived/imcs21_eval/preds/pediamind-imcs21.jsonl
  $PY training/summarize_results.py
  echo "== ALL DONE $(date +%T)"
} >> "$LOG" 2>&1
