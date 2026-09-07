# Linux Docker 部署

## 目录与入口

- 部署目录：`/home/leping/ai-amazon-agent-prod`
- Compose 目录：`/home/leping/ai-amazon-agent-prod/deploy/linux`
- 迁移测试入口：`http://127.0.0.1:18080`
- 数据库只在 Docker 内部网络开放，不映射宿主机端口。

## 常用命令

```bash
cd /home/leping/ai-amazon-agent-prod/deploy/linux
docker compose --env-file .env -f compose.yaml up -d postgres api gateway
docker compose --env-file .env -f compose.yaml ps
docker compose --env-file .env -f compose.yaml logs --tail=200 api gateway
curl --fail http://127.0.0.1:18080/api/v1/health
```

重新构建并滚动启动：

```bash
docker compose --env-file .env -f compose.yaml build api gateway
docker compose --env-file .env -f compose.yaml up -d api gateway
```

## 持久化数据

- PostgreSQL：Docker 卷 `ai-amazon-agent_postgres-data-v18`
- 市场调研附件：`deploy/linux/runtime/api-data`
- NAS：由 `.env` 中的 `NAS_HOST_PATH` 控制；正式挂载前保持禁用。

`.env` 必须保持权限 `600`，不得提交到 Git。API Key 只从 `.env` 读取。

## Cloudflare Tunnel

`cloudflared` 使用 Compose 的 `tunnel` profile。只有在 `cloudflared/` 中放入已审核的配置和凭据后才能启动：

```bash
docker compose --env-file .env -f compose.yaml --profile tunnel up -d cloudflared
```

切换 Tunnel 前先做最终数据库增量同步，并确认 Windows 回滚入口可用。
