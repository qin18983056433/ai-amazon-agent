@echo off
rem 用 lepingComment 自带的 venv 启动后端（不要再用旧目录 D:\桌面\leping 的 venv）
rem 说明：-WorkingDirectory 必须是本目录，uvicorn 才能加载 app.main:app（本项目的代码）
cd /d %~dp0
set PYTHONUNBUFFERED=1
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
