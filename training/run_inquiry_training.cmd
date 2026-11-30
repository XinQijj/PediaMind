@echo off
rem Fine-tune the question model on IMCS-21 doctor questions (about 20-40 minutes on an RTX 5060 laptop GPU).
rem Log: data\derived\inquiry_eval\train.log ; adapter: ..\tools\models\pediamind-ask-lora
cd /d "%~dp0.."
set PYTHONIOENCODING=utf-8
title PediaMind question-model training
"%~dp0..\..\tools\llm-venv\Scripts\llamafactory-cli.exe" train training\qlora_inquiry.yaml > data\derived\inquiry_eval\train.log 2>&1
echo TRAINING_EXIT %errorlevel% %date% %time% >> data\derived\inquiry_eval\train.log
