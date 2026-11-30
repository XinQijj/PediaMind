@echo off
rem Fine-tune Qwen3-4B on IMCS-21 (about 2.5 hours on an RTX 5060 laptop GPU).
rem Log: data\derived\imcs21_eval\train.log ; adapter: ..\tools\models\pediamind-imcs21-lora
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
title PediaMind training
"%~dp0..\..\tools\llm-venv\Scripts\llamafactory-cli.exe" train training\qlora_imcs21.yaml > data\derived\imcs21_eval\train.log 2>&1
echo TRAINING_EXIT %errorlevel% %date% %time% >> data\derived\imcs21_eval\train.log
