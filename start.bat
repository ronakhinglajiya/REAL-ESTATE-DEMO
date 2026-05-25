@echo off
REM ====================================================================
REM  Ahmedabad Homes — Voice Agent Demo launcher
REM  Starts ngrok (reserved domain) + FastAPI server, opens dashboard.
REM ====================================================================

setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [start] .venv not found. Run:  python -m venv .venv  ^&^&  pip install -r requirements.txt
  pause
  exit /b 1
)

if not exist ".env" (
  echo [start] .env not found. Copy .env.example to .env and fill it in.
  pause
  exit /b 1
)

REM Read PUBLIC_HOST from .env (strip any scheme/whitespace)
set "NGROK_DOMAIN="
for /f "usebackq tokens=1,2 delims==" %%a in (".env") do (
  if /i "%%a"=="PUBLIC_HOST" set "NGROK_DOMAIN=%%~b"
)
set "NGROK_DOMAIN=%NGROK_DOMAIN:https://=%"
set "NGROK_DOMAIN=%NGROK_DOMAIN:http://=%"
set "NGROK_DOMAIN=%NGROK_DOMAIN: =%"

echo [start] ngrok domain: %NGROK_DOMAIN%

REM 1) ngrok in its own window
if defined NGROK_DOMAIN (
  start "ngrok" cmd /k "ngrok http --domain=%NGROK_DOMAIN% 5050"
) else (
  start "ngrok" cmd /k "ngrok http 5050"
)

REM 2) FastAPI server in its own window
start "agent-server" cmd /k ".venv\Scripts\python.exe -u -m uvicorn server:app --host 0.0.0.0 --port 5050 --log-level warning"

REM 3) Give them a moment to boot, then open the dashboard
timeout /t 5 /nobreak >nul
start "" "http://localhost:5050/dashboard"

echo.
echo [start] Two windows opened:
echo   - ngrok       (tunnel)
echo   - agent-server (FastAPI on :5050)
echo Dashboard:  http://localhost:5050/dashboard
echo Close those windows or press Ctrl+C in them to stop.
echo.
endlocal
