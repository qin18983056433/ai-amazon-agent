# agent.csleping.com 外网入口

## 网络边界

Cloudflare Tunnel 只能转发到 `http://127.0.0.1:8080`。不得为 `5173`、`8000`、`8899`、PostgreSQL、Hermes、MCP、NAS 或 ComfyUI 创建公网路由。

```text
https://agent.csleping.com
  -> Cloudflare Access
  -> Cloudflare Tunnel
  -> Caddy 127.0.0.1:8080
       -> /api/v1/reports*  192.168.10.19:8001
       -> /api/*            127.0.0.1:8000
       -> /*                apps/web/dist
```

## 本机生产启动

1. 构建前端：

   ```powershell
   cd apps\web
   npm.cmd run build
   ```

2. 只在本机启动 FastAPI：

   ```powershell
   cd apps\api
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
   ```

3. 启动 Caddy 网关：

   ```powershell
   powershell -ExecutionPolicy Bypass -File deploy\run-production-gateway.ps1
   ```

4. 在启动 Tunnel 前先验证：

   ```text
   http://127.0.0.1:8080/
   http://127.0.0.1:8080/api/v1/health
   ```

## Cloudflare 顺序

1. 创建 Access Self-hosted 应用 `agent.csleping.com`。
2. 设置默认拒绝，Allow 规则只包含员工邮箱。
3. 启用 One-time PIN 或公司身份提供商。
4. 创建 Named Tunnel，服务地址仅为 `http://127.0.0.1:8080`。
5. 安装 `cloudflared` Windows Service。
6. 分别从内网和外网验证登录、API、上传、下载和长任务轮询。
