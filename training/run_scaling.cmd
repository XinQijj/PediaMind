@echo off
rem Data-scaling check of the question model (training/prepare_scaling.py), each size trained to convergence:
rem 25 %% / 50 %% / 100 %% of IMCS-21 and IMCS-21 + MedDG, same recipe, early stopping on the validation loss
rem (training/scaling/qlora_ask_conv_*.yaml). Then all four are evaluated the original way (next-question hit rate
rem + 200 simulated parents, ask and ask_kb arms); last, the two fixed-2-epoch models trained first (25 %%, 50 %%) for
rem comparison. Needs the GPU: stops the local model server first and starts it again at the end. Plug the laptop in.
rem Log: data\derived\inquiry_eval\scaling_run.log ; done marker: scaling_done.txt
setlocal enabledelayedexpansion
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
title PediaMind data-scaling run
set LOG=data\derived\inquiry_eval\scaling_run.log
set PY=..\tools\llm-venv\Scripts\python.exe
if exist data\derived\inquiry_eval\scaling_done.txt del data\derived\inquiry_eval\scaling_done.txt
echo START_CONVERGENCE %date% %time% >> %LOG%
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'serve_local_model' -and $_.Name -ne 'powershell.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 15 /nobreak >nul
rem prescribing models evaluated before the sampled decoding existed: add it (training/eval_medication_llm.py sampled)
for %%n in (imcs25 imcs50) do (
  findstr /c:"\"sampled\"" data\derived\inquiry_eval\med_llm_eval__med_conv_%%n.json >nul 2>&1
  if errorlevel 1 (
    echo SAMPLED med_conv_%%n !date! !time! >> %LOG%
    %PY% training\eval_medication_llm.py sampled --adapter ..\tools\models\scaling\med-conv-%%n --tag med_conv_%%n >> %LOG% 2>&1
    echo SAMPLED_EXIT med_conv_%%n !errorlevel! !date! !time! >> %LOG%
  )
)
rem child-memory with/without test (training\run_memory_eval.cmd); it skips itself once done
if exist "%~dp0run_memory_eval.cmd" call "%~dp0run_memory_eval.cmd"
for %%n in (imcs25 imcs50 imcs100 imcs100_meddg) do (
  if exist "..\tools\models\scaling\ask-conv-%%n\adapter_model.safetensors" (
    echo SKIP_TRAIN conv-%%n already trained >> %LOG%
  ) else (
    echo TRAIN conv-%%n !date! !time! >> %LOG%
    "..\tools\llm-venv\Scripts\llamafactory-cli.exe" train training\scaling\qlora_ask_conv_%%n.yaml > data\derived\inquiry_eval\scaling_train_conv_%%n.log 2>&1
    echo TRAIN_EXIT conv-%%n !errorlevel! !date! !time! >> %LOG%
  )
)
for %%n in (imcs25 imcs50 imcs100 imcs100_meddg) do (
  echo EVAL conv_%%n !date! !time! >> %LOG%
  %PY% training\eval_inquiry_llm.py local --arms nextq,ask,ask_kb --n 200 --k 10 --ask-adapter ..\tools\models\scaling\ask-conv-%%n --tag conv_%%n >> %LOG% 2>&1
  echo EVAL_EXIT conv_%%n !errorlevel! !date! !time! >> %LOG%
)
for %%n in (imcs25 imcs50) do (
  echo EVAL fixed2ep_%%n !date! !time! >> %LOG%
  %PY% training\eval_inquiry_llm.py local --arms nextq,ask,ask_kb --n 200 --k 10 --ask-adapter ..\tools\models\scaling\ask-%%n --tag fixed2ep_%%n >> %LOG% 2>&1
  echo EVAL_EXIT fixed2ep_%%n !errorlevel! !date! !time! >> %LOG%
)
rem child-memory with/without test (training\run_memory_eval.cmd); it skips itself once done
if exist "%~dp0run_memory_eval.cmd" call "%~dp0run_memory_eval.cmd"
echo END %date% %time% >> %LOG%
start "PediaMind local model" cmd /c "%~dp0serve_local_model.cmd"
echo done %date% %time% > data\derived\inquiry_eval\scaling_done.txt
