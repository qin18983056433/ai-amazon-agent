#!/usr/bin/env bash
# 用 lepingComment 自带的 venv 启动后端（git-bash 版）
# 用法：bash apps/api/start_api.sh
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONUNBUFFERED=1
exec ./.venv/Scripts/python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
