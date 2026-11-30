@echo off
rem Local-model part of the inquiry evaluation (needs the GPU; stop serve_local_model.cmd first).
rem next-question hit rate, reading the parent's words, then four questioning arms on 200 test consultations.
rem Log: data\derived\inquiry_eval\local_run.log  (about one hour on an RTX 5060 laptop GPU)
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
title PediaMind inquiry evaluation
"%~dp0..\..\tools\llm-venv\Scripts\python.exe" training\eval_inquiry_llm.py local --arms nextq,extract,ask,ask_kb,base_kb,base_free --n 200 --k 10 > data\derived\inquiry_eval\local_run.log 2>&1
echo EVAL_EXIT %errorlevel% %date% %time% >> data\derived\inquiry_eval\local_run.log
