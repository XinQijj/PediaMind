@echo off
rem ============================================================================
rem  PediaMind: start the website and a public https link (Cloudflare quick tunnel).
rem  Double-click this file. Two windows open; keep BOTH open:
rem    "PediaMind website"      the site itself on http://127.0.0.1:8765
rem    "PediaMind public link"  the tunnel; the public address is printed there
rem  The public address changes every time this starts. The current one is also
rem  saved in ..\tools\cloudflared\public_link.txt
rem  To stop: close both windows (or press Ctrl+C in them).
rem  Link dead but the website still runs? Just double-click this file again: it replaces the tunnel
rem  and keeps the running website.
rem ============================================================================
setlocal
cd /d "%~dp0"
set "CF=%~dp0..\tools\cloudflared\cloudflared.exe"
set "LOG=%~dp0..\tools\cloudflared\public_link.log"
set "OUT=%~dp0..\tools\cloudflared\public_link.txt"

if not exist ".venv\Scripts\python.exe" (echo Python environment .venv not found & pause & exit /b 1)
if not exist "%CF%" (echo cloudflared.exe not found in tools\cloudflared & pause & exit /b 1)
rem an old tunnel stops working for good once Cloudflare drops its address ("Tunnel not found"):
rem close it and make a new one
taskkill /im cloudflared.exe /f >nul 2>&1
timeout /t 1 /nobreak >nul
if exist "%LOG%" del "%LOG%"
if exist "%OUT%" del "%OUT%"

rem start the website only if it is not already running
curl.exe -s -o nul -m 3 http://127.0.0.1:8765/api/health
if errorlevel 1 (
  start "PediaMind website" cmd /k ".venv\Scripts\python.exe -m app"
  timeout /t 4 /nobreak >nul
) else (
  echo The website is already running on http://127.0.0.1:8765
)
rem http2 instead of QUIC: the Clash proxy on this PC blocks QUIC (UDP 7844)
start "PediaMind public link" cmd /k ""%CF%" tunnel --protocol http2 --url http://127.0.0.1:8765 --logfile "%LOG%""

echo Waiting for the public link...
powershell -NoProfile -Command "$f=$env:LOG; for($i=0;$i -lt 60;$i++){ if(Test-Path $f){ $m = Select-String -Path $f -Pattern 'https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1; if($m){ $u=$m.Matches[0].Value; Set-Content -Path $env:OUT -Value $u -Encoding ascii; Write-Host ''; Write-Host ('  Public link:  ' + $u) -ForegroundColor Green; Write-Host '  (saved to tools\cloudflared\public_link.txt; it may take ~30 s to become reachable)'; exit 0 } }; Start-Sleep -Seconds 1 }; Write-Host 'No link yet - look at the PediaMind public link window.'"
echo.
echo You can close THIS window. Keep the two PediaMind windows open.
pause
