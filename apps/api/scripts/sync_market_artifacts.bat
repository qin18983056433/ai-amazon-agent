@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
rem 同步市场调研产物到本机镜像目录（评论分析只读用），可手动运行，也可由计划任务定时调用
cd /d "%~dp0.."
".venv\Scripts\python.exe" scripts\sync_market_artifacts.py >> "%~dp0sync_market_artifacts.log" 2>&1
