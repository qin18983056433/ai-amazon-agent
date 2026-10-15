# 从本机正在运行的 RAG 容器里导出一份数据快照到 init/rag-kb.dump
#
# 用法（在仓库根目录执行）：
#   powershell -ExecutionPolicy Bypass -File docker-compose/rag-kb/导出向量库数据.ps1
#
# 导出后 init/rag-kb.dump 就是这个知识库的全部数据（评论原文 + 向量）。
# 注意：该文件含内部评论数据，不要提交 git，也不要上传公共仓库。

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$initDir = Join-Path $root 'init'
$container = if ($env:RAG_CONTAINER) { $env:RAG_CONTAINER } else { 'agent-rag-pgvector' }
$dbUser = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { 'agent' }
$dbName = if ($env:POSTGRES_DB) { $env:POSTGRES_DB } else { 'amazon_agent_rag' }
$target = Join-Path $initDir 'rag-kb.dump'

New-Item -ItemType Directory -Path $initDir -Force | Out-Null

Write-Host "从容器 $container 导出 $dbName ..." -ForegroundColor Cyan
docker exec $container pg_dump -U $dbUser -d $dbName -Fc -f /tmp/rag-kb.dump
docker cp "${container}:/tmp/rag-kb.dump" $target
docker exec $container rm -f /tmp/rag-kb.dump

$size = [math]::Round((Get-Item -LiteralPath $target).Length / 1MB, 1)
Write-Host "已导出：$target（$size MB）" -ForegroundColor Green
Write-Host "下一步：docker compose -f docker-compose/rag-kb/docker-compose.yaml up -d --build" -ForegroundColor Cyan
