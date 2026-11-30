@echo off
rem Qwen3-4B prescribing model, data-scaling curve (training/prepare_med_sft.py): 25 %% / 50 %% / 100 %% of IMCS-21 and
rem IMCS-21 + MedDG, each trained to convergence (training/scaling/qlora_med_conv_*.yaml), then each evaluated like the
rem logistic-regression prescribing model (training/eval_medication_llm.py, IMCS-21 test, 811 consultations).
rem Afterwards the question-model scaling run (training\run_scaling.cmd) continues; it restarts the local model server
rem and writes scaling_done.txt at the end. Needs the GPU; plug the laptop in.
rem Log: data\derived\inquiry_eval\med_scaling_run.log
setlocal enabledelayedexpansion
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
title PediaMind prescribing-model scaling run
set LOG=data\derived\inquiry_eval\med_scaling_run.log
set PY=..\tools\llm-venv\Scripts\python.exe
echo START %date% %time% >> %LOG%
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'serve_local_model' -and $_.Name -ne 'powershell.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 10 /nobreak >nul
for %%n in (imcs25 imcs50 imcs100 imcs100_meddg) do (
  if exist "..\tools\models\scaling\med-conv-%%n\adapter_model.safetensors" (
    echo SKIP_TRAIN med-conv-%%n already trained >> %LOG%
  ) else (
    echo TRAIN med-conv-%%n !date! !time! >> %LOG%
    "..\tools\llm-venv\Scripts\llamafactory-cli.exe" train training\scaling\qlora_med_conv_%%n.yaml > data\derived\inquiry_eval\med_train_conv_%%n.log 2>&1
    echo TRAIN_EXIT med-conv-%%n !errorlevel! !date! !time! >> %LOG%
  )
  echo EVAL med_conv_%%n !date! !time! >> %LOG%
  %PY% training\eval_medication_llm.py local --adapter ..\tools\models\scaling\med-conv-%%n --tag med_conv_%%n >> %LOG% 2>&1
  echo EVAL_EXIT med_conv_%%n !errorlevel! !date! !time! >> %LOG%
)
echo END %date% %time% >> %LOG%
echo med done %date% %time% > data\derived\inquiry_eval\med_scaling_done.txt
call "%~dp0run_scaling.cmd"
