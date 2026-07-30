@echo off
setlocal enabledelayedexpansion

set ROOT=%~dp0
set WEB_DIR=%ROOT%apps\web
set API_DIR=%ROOT%apps\api
set API_PORT=8000
set WEB_PORT=5173

if not defined VITE_API_TARGET set VITE_API_TARGET=http://127.0.0.1:%API_PORT%

echo Starting backend on 0.0.0.0:%API_PORT%...
start "ai-amazon-agent-api" cmd /k "cd /d "%API_DIR%" && python run.py"

timeout /t 2 /nobreak >nul

echo Starting frontend on 0.0.0.0:%WEB_PORT%...
start "ai-amazon-agent-web" cmd /k "cd /d "%WEB_DIR%" && npm run dev -- --host 0.0.0.0"

echo.
echo Services started:
echo - Frontend: http://localhost:%WEB_PORT%
echo - Backend:  http://localhost:%API_PORT%
echo - LAN frontend: http://<your-ip>:%WEB_PORT%
echo - LAN backend:  http://<your-ip>:%API_PORT%
echo.
echo You can close this window now. The servers run in separate terminals.
pause
