# 管理员模型与算力面板

入口：管理员导航 → 模型与算力（`/workspace/admin-compute`）。接口：`GET /api/v1/admin/compute`，沿用管理员鉴权，非管理员返回 403；不提供任何控制操作。

## 数据来源与边界

- 模型机地址复用 `REVIEW_INTELLIGENCE_MODEL_ENDPOINT` 和 `REVIEW_RAG_EMBEDDING_ENDPOINT`，同主机合并。只读访问 Ollama `/api/ps`、`/api/tags`，不会调用生成、拉取、加载或卸载接口。
- Ollama 加载模型、模型运行显存和当前实例上下文直接取运行时响应。模型显存单位为 bytes，页面换算 GiB；无法据此推断单卡分配。其它运行时单独登记与检测，不混入 Ollama 加载数量。
- 每卡 NVIDIA 型号、总/已用/空闲显存（MiB）、利用率和温度来自独立采集器。未接入则显示未配置，不把未知值显示为 0。
- 在线指模型接口响应有效，不等于主机电源状态；GPU 采集器与模型服务可独立失败。
- 队列读取图片批量项、图片生成记录、市场调研、视频数据库任务状态及评论分析 `jobs/*/status.json`。批量项与生成记录可能关联，二者不可相加。不启动 worker、不恢复任务、不创建目录、不修改记录。展示的是应用持久化任务状态，非 GPU 调度器队列；未覆盖同步请求尚未落库阶段及 MiniMax 等云端内部队列。评论扫描上限 2000 条，达到上限或损坏记录会提示统计不完整。
- 最近错误仅为应用失败任务摘要，不是完整系统日志；不返回提示词、原始请求、配置密钥。各数据库来源取最近 10 条，合并最多 20 条，错误链接/邮箱/凭证脱敏。
- 前端 15 秒轮询、后台/离页暂停，避免请求重叠；失败时标明保留旧快照。后端指标缓存默认 10 秒，任务状态每次重读，HTTP 禁止共享缓存。源接口无效和成功返回空列表分开处理。

## 可选：模型机 GPU 采集器

2026-10-30 已在模型机 `192.168.10.14` 部署只读采集器。线上应用容器和前端尚未发布此功能。

前提：模型机 Python 3.10+，安装 NVIDIA 驱动，`nvidia-smi` 在服务账号 PATH 中。采集器无第三方依赖；只运行固定的只读 `nvidia-smi` 查询，不使用 shell。

1. 将 `services/compute-metrics/server.py` 部署到模型机。
2. 在服务环境设置随机的 `COMPUTE_METRICS_TOKEN`（至少 32 字符），不要提交仓库、URL 或浏览器。通过受限环境文件或服务管理器提供。
3. 启动：`python server.py --bind <模型机内网IP> --port 9109`（默认仅监听本机）。通过 `COMPUTE_METRICS_ALLOWED_CLIENTS` 设置允许访问的来源 IP，逗号分隔，默认只允许回环。用 systemd / Windows 计划任务托管。进程账号无需管理员或 root。
4. 防火墙仅放行 API 主机到该端口，**禁止公网暴露**。HTTP Bearer 不加密，仅可用于隔离可信内网；跨不可信网络应使用 TLS 反向代理或安全隧道。
5. 在 API 进程环境中配置（Docker 需显式传入容器环境，不是只修改宿主机文件）：

```dotenv
COMPUTE_METRICS_URL=http://<模型机内网IP>:9109/metrics
COMPUTE_METRICS_TOKEN=<与采集器相同的随机令牌>
# 或设置 COMPUTE_METRICS_TOKEN_FILE，读取受限权限的令牌文件（TOKEN 优先）
COMPUTE_MONITOR_TIMEOUT_SECONDS=3
COMPUTE_MONITOR_CACHE_SECONDS=10
```

6. 后端发布时重建/重启 API 才会加载新代码和配置；前端需要重新构建发布。**线上应用发布未在本轮执行。**模型服务本身无需重启。

### 当前 Windows 部署

- 主机：`192.168.10.14`，两张 NVIDIA RTX PRO 6000 Blackwell Workstation Edition，每卡驱动报告 97887 MiB。
- 安装目录：`C:\ProgramData\AmazonAgentComputeMetrics`；任务：`AmazonAgentComputeMetrics`，开机启动，使用 LocalService 低权限身份，失败后自动重试。
- 监听：`192.168.10.14:9109`，应用与 Windows 防火墙同时限制来源 `192.168.10.19`（后端）、`192.168.10.12`（当前开发机）、回环。
- 令牌：模型机安装目录下 `token.txt`，仅 SYSTEM、管理员及 LocalService 可读；开发机副本位于用户私有 secrets 目录，不在仓库内，路径写入本地 API `.env`，未写入令牌明文。
- 现有 Python 目录 ACL 不允许 LocalService 访问，因此复制了独立标准库运行时到 `runtime/`；不复制 site-packages、模型、AI 依赖，不修改原 Python 目录 ACL。安装脚本为 `install-windows.ps1` 与 `install-runtime.ps1`（初次安装；遇到已有部署会停止，不覆盖）。
- 未重启 Ollama、ComfyUI 或其它模型服务；未调整显存和模型配置。
- 任务管理：`Get-ScheduledTask -TaskName AmazonAgentComputeMetrics`；仅重启采集器可用 `Stop-ScheduledTask` / `Start-ScheduledTask`。不得将其替换为重启模型服务。

### 非 Ollama 模型识别（2026-11-02）

已升级模型机采集器；本地前后端已补充独立部署模型区域，线上应用未发布。

- 登记表：采集器目录的 `models.json`，可用 `COMPUTE_METRICS_MODELS_FILE` 指定；示例见 `services/compute-metrics/models.windows.json`。这是受文件权限保护的管理员配置，非浏览器可提交的扫描路径。最多 16 条，逐个 stat 已登记文件，不遍历磁盘、不读取权重。
- FLUX2：Diffusers 独立 API，实测 `GET http://127.0.0.1:7866/health` 的 `model_loaded=true`。模型进程 PID 29232，启动时间仍为 2026-10-15，未因本次采集器升级重启。
- LTX2.3：模型权重与 LTX Desktop 文件已检测。后台源代码定义端口 41954，健康字段 `models_loaded` 与 `active_model`；本次未检测到该端口监听，故服务不可达、加载状态未知。未自动启动桌面程序或加载权重。未来健康接口可达时按其实际返回更新；其状态是视频流水线状态，不独立证明具体权重版本。
- 登记文件存在不代表整套模型依赖完整或已加载。健康接口超时、响应无效及字段缺失都不等于“未加载”。显存/单卡分配/上下文未提供时保留未知，不用整卡使用量冒充模型使用量。Windows NVIDIA 当前进程显存返回 N/A，未据此推算。
- 采集器仅允许 loopback 的 `/health` GET，拒绝其它路径、外部地址、凭证 URL、查询参数和重定向；不请求预测、生成、下载、加载、卸载接口。
- 每个健康请求最多读取 64 KiB，连接超时 1 秒；沿用采集器 5 秒缓存。旧采集器未提供登记字段时，后端明确显示未获取；登记记录无效不影响有效 GPU 数据。
- 升级备份：`C:\ProgramData\AmazonAgentComputeMetrics\backups\20261102T084715`。仅重启 `AmazonAgentComputeMetrics` 计划任务，令牌、来源限制、原模型服务和原 Python ACL 保持不变。

采集器只有令牌保护的 `GET /metrics`，无 CORS、无控制端点。未授权 401，GPU 不可读 503。不跟随重定向，避免泄露采集令牌；API 不返回采集令牌。管理员也不能通过面板提交任意采集 URL。

## 验证

先安装测试依赖：API 目录运行 `python -m pip install -r requirements-dev.txt`。执行 `python -m pytest tests/test_compute_monitor.py -q`。
前端目录：`npm run build`。单元测试覆盖管理员权限、真实零值/未知值区分、接口异常、缓存、防止密钥泄漏、队列只读、导出器解析与只读 HTTP。
