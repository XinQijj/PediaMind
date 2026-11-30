@echo off
rem Start the IMCS-21 fine-tuned pediatric model on this computer (OpenAI-compatible API on 127.0.0.1:8001).
rem The website uses it when pediamind\.env has LOCAL_LLM_BASE_URL=http://127.0.0.1:8001/v1
rem Keep this window open. It uses at most 4.5 GB of GPU memory and answers one request at a time.
rem Plug the laptop in first: on battery the GPU is slow and the computer may go to sleep.
title PediaMind local model
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
"%~dp0..\..\tools\llm-venv\Scripts\python.exe" training\serve_local_model.py
pause
