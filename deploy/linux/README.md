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

## 浏览器直传 COS

参考图上传由 API 签发 10 分钟短期 PUT 地址，浏览器直接上传到图片 Bucket，再由 API 调用内部 COS 服务核验对象大小和类型。旧 `/api/v1/image/upload` 保留为逐文件兼容兜底。

图片 Bucket 的 CORS 应只允许实际业务来源（例如 `https://agent.csleping.com` 和本地开发地址），允许 `PUT,HEAD,GET`，允许请求头 `Content-Type`，并暴露 `ETag`。Bucket 密钥仍只保存在 `.env`，不会发送到浏览器。

## 第三期 Skill 发布管理

Skill Manager 位于独立的 `skill-management` profile，不随普通业务容器自动启动。正式启用前需在 `.env` 填写独立内部 Token、Hermes Skill 父目录、不可变发布归档目录及 Hermes 受控 reload/health URL：

```bash
docker compose --env-file .env -f compose.yaml --profile skill-management up -d --build hermes-skill-manager
```

Linux 上的 Hermes Gateway 运行在宿主机时，推荐使用以下内部地址；reload
接口必须使用独立 Bearer Token，且不得通过 Gateway 或 Cloudflare 暴露：

```bash
HERMES_RELOAD_URL=http://host.docker.internal:8642/internal/skills/reload
HERMES_HEALTH_URL=http://host.docker.internal:8642/health
```

当前 Hermes 版本未原生暴露 reload REST API 时，先备份 Hermes 的
`gateway/platforms/api_server.py`，再从 Hermes 仓库根目录应用本目录中的
`hermes-api-control.patch`。该补丁只增加两个市场调研 Skill 的受限 reload
入口，并读取 Hermes `.env` 中的 `HERMES_CONTROL_TOKEN`。

发布只允许两个白名单市场调研 Skill 的 `SKILL.md` 与 `references/*.md`。服务会归档当前版本、在同一文件系统原子切换、触发 Hermes reload 和健康检查；任一步失败都会恢复旧目录。API 在切换期间拒绝该模块新任务，并把 Git 待同步清单写入 `/app/data/skill-management/git-outbox`。默认不连接 GitHub；配置专用最小权限 Token 后，管理员可将某条成功发布记录同步为独立 `skill-release/*` 分支和面向 `main` 的 PR，不会直接改写主分支。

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
- Skill 基线、草稿、活动快照、发布审计和 Git 待同步清单：`deploy/linux/runtime/api-data/skill-management`。
- NAS：由 `.env` 中的 `NAS_HOST_PATH` 控制；正式挂载前保持禁用。
- COS：对象直接存储在腾讯云，容器本身没有需要持久化的业务卷。

`.env` 必须保持权限 `600`，不得提交到 Git。API Key 只从 `.env` 读取。

## Cloudflare Tunnel

`cloudflared` 使用 Compose 的 `tunnel` profile。只有在 `cloudflared/` 中放入已审核的配置和凭据后才能启动：

```bash
docker compose --env-file .env -f compose.yaml --profile tunnel up -d cloudflared
```

切换 Tunnel 前先做最终数据库增量同步，并确认 Windows 回滚入口可用。
