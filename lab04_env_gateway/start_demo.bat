@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py -3"
) else (
  set "PY=python"
)

echo ============================================
echo  Lab04 ENV Gateway - simulate mode
echo  URL: http://127.0.0.1:8765
echo  Close the gateway window or press Ctrl+C to stop.
echo ============================================

start "Lab04 ENV Gateway" cmd /k "%PY% src\exp4_gateway.py --simulate --seed-history --http-port 8765"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8765"
exit /b 0
