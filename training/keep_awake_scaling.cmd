@echo off
rem Keep the computer awake while training\run_scaling.cmd runs (ends when scaling_done.txt appears, at most 24 h).
title PediaMind keep awake (data-scaling run)
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File training\keep_awake_until.ps1 "%~dp0..\data\derived\inquiry_eval\scaling_done.txt" 24
