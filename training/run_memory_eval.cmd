@echo off
rem With vs without child memory (training/eval_memory.py), questioner = the question model + harness (the website's
rem way), opening words read by rules + the record model. Needs the GPU (about 2 h); called by run_scaling.cmd between
rem its GPU jobs, or on its own when nothing else uses the GPU. Skips itself once it has finished successfully.
rem Log: data\derived\inquiry_eval\scaling_run.log ; done marker: memory_eval_done.txt
setlocal
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
set MLOG=data\derived\inquiry_eval\scaling_run.log
set MPY=..\tools\llm-venv\Scripts\python.exe
if exist data\derived\inquiry_eval\memory_eval_done.txt (
  echo SKIP_MEMORY_EVAL already done >> %MLOG%
  goto :eof
)
echo MEMORY_EVAL %date% %time% >> %MLOG%
%MPY% training\eval_memory.py local --n 200 >> %MLOG% 2>&1
set RC=%errorlevel%
echo MEMORY_EVAL_EXIT memory %RC% %date% %time% >> %MLOG%
if "%RC%"=="0" echo done %date% %time% > data\derived\inquiry_eval\memory_eval_done.txt
endlocal
