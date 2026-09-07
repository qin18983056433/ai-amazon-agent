# Linux Docker 部署

## 目录与入口

- 部署目录：`/home/leping/ai-amazon-agent-prod`
- Compose 目录：`/home/leping/ai-amazon-agent-prod/deploy/linux`
- 迁移测试入口：`http://127.0.0.1:18080`
- 数据库只在 Docker 内部网络开放，不映射宿主机端口。

## 常用命令

```bash
cd /home/leping/ai-amazon-agent-prod/deploy/linux
docker compose --env-file .env -f compose.yaml up -d postgres cos-upload api gateway
docker compose --env-file .env -f compose.yaml ps
docker compose --env-file .env -f compose.yaml logs --tail=200 cos-upload api gateway
curl --fail http://127.0.0.1:18080/api/v1/health
```

重新构建并滚动启动：

```bash
docker compose --env-file .env -f compose.yaml build cos-upload api gateway
docker compose --env-file .env -f compose.yaml up -d cos-upload api gateway
```

`cos-upload` 不映射宿主机端口，只能由 Compose 内部服务通过
`http://cos-upload:8899` 访问。它同时负责图片持久化和市场调研 COS
签名/校验，因此 Linux 生产不再依赖 Windows 的 `192.168.10.12:8899`。

市场调研报告对象键采用精确白名单：`raw.xlsx`、`cleaned.xlsx`、
`review.xlsx`、`report.xlsx`、`report.md`。不得放宽为任意
`reports/*.xlsx`；详细规则见 `services/cos-upload/README.md`。

首次切换时应先单独启动并验证上传服务，再重建 API：

```bash
docker compose --env-file .env -f compose.yaml up -d --build cos-upload
docker compose --env-file .env -f compose.yaml exec -T cos-upload \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8899/health?deep=true', timeout=15).read().decode())"
docker compose --env-file .env -f compose.yaml up -d --no-deps --force-recreate api
curl --fail http://127.0.0.1:18080/api/v1/health
```

如果切换失败，将 API 的两个 Compose 覆盖地址临时改回原 Windows 地址并仅重建
API 即可回滚；数据库和 Gateway 不需要重启。

## 持久化数据

- PostgreSQL：Docker 卷 `ai-amazon-agent_postgres-data-v18`
- 市场调研附件：`deploy/linux/runtime/api-data`
- Skill 初始基线与管理员草稿：`deploy/linux/runtime/api-data/skill-management`；第二期仅保存和校验，不会发布到 Hermes。
- NAS：由 `.env` 中的 `NAS_HOST_PATH` 控制；正式挂载前保持禁用。
- COS：对象直接存储在腾讯云，容器本身没有需要持久化的业务卷。

`.env` 必须保持权限 `600`，不得提交到 Git。API Key 只从 `.env` 读取。

## Cloudflare Tunnel

`cloudflared` 使用 Compose 的 `tunnel` profile。只有在 `cloudflared/` 中放入已审核的配置和凭据后才能启动：

```bash
docker compose --env-file .env -f compose.yaml --profile tunnel up -d cloudflared
```

切换 Tunnel 前先做最终数据库增量同步，并确认 Windows 回滚入口可用。
