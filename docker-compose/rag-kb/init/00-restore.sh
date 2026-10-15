#!/bin/sh
# 首次启动（数据目录为空）时由官方 entrypoint 执行。
# 有 dump 就导入，没有就跳过——不阻断启动。
set -e

DUMP=/docker-entrypoint-initdb.d/rag-kb.dump
if [ -f "$DUMP" ]; then
    echo "[rag-kb] 检测到数据文件，开始导入到 ${POSTGRES_DB} ..."
    pg_restore --no-owner --no-privileges --role "$POSTGRES_USER" -d "$POSTGRES_DB" "$DUMP"
    echo "[rag-kb] 数据导入完成"
else
    echo "[rag-kb] 未提供数据文件（init/rag-kb.dump），本次启动为空库；表结构由后端自动创建。"
fi
