@echo off
rem 本机启动 COS Upload / Artifact Service（市场调研报告签名与图片直传）
rem 配置在 services\cos-upload\.env（已被 .gitignore 忽略），日志写 cos-service.log
cd /d %~dp0
setlocal enabledelayedexpansion
set PYTHONUNBUFFERED=1
for /f "usebackq tokens=1,* delims==" %%a in (".env") do (
    if not "%%a"=="" (
        set "line=%%a"
        if not "!line:~0,1!"=="#" set "%%a=%%b"
    )
)
".venv\Scripts\python.exe" -m uvicorn app:app --host 0.0.0.0 --port 8899 > cos-service.log 2>&1
