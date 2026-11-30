@echo off
rem Restart only the website (for example after editing .env).
rem The "PediaMind public link" window keeps running, so the public address stays the same.
cd /d "%~dp0"
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'cmd.exe' -and $_.CommandLine -match 'python.exe -m app' } | ForEach-Object { taskkill /PID $_.ProcessId /T /F | Out-Null }"
timeout /t 2 /nobreak >nul
start "PediaMind website" cmd /k ".venv\Scripts\python.exe -m app"
echo Website restarted on http://127.0.0.1:8765 (public link unchanged).
timeout /t 3 /nobreak >nul
