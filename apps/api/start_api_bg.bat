@echo off
rem 后台启动后端（日志写 api-server.log / api-server.err.log），用本目录自带 venv
cd /d %~dp0
set PYTHONUNBUFFERED=1
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > api-server.log 2>&1
