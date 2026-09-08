# External Services

这份文档面向 **Codex / 其他智能体 / 新接手开发者**，用于说明 `ai-amazon-agent` 依赖的外部服务、配置项、调用边界和常见故障点。

这个项目不是一个完全自包含的前后端应用。很多功能能否正常工作，取决于外部服务是否在线、地址是否正确、返回格式是否符合预期、网络与权限是否可用。

---

## 1. 总览

当前项目主要依赖以下外部服务：

| 服务 | 主要用途 | 典型调用方 | 是否核心依赖 |
|---|---|---|---|
| PostgreSQL | 用户、历史、模板、任务等结构化数据存储 | FastAPI 后端 | 是 |
| Teable | 业务协作数据底座，预留给运营/任务/表格数据 | FastAPI 后端 | 中 |
| Hermes Agent | 通用智能体 / LLM 推理能力 | FastAPI 后端 | 是，Agent/Listing 相关依赖 |
| Image Agent | 文生图上游任务提交与轮询 | FastAPI 后端 | 是，图片工作区依赖 |
| FLUX2 本地服务 | 本地图片生成 / 取消任务 | FastAPI 后端 | 是，部分图片链路依赖 |
| Image Upload Service | 图片上传与 COS 持久化 | FastAPI 后端 | 是，图库持久化依赖 |
| Hermes Skill Manager | 两个市场调研 Skill 的原子发布、reload、健康检查与回滚 | 管理员 API（内网服务间鉴权） | 否；不可用时仅关闭发布功能 |
| ComfyUI | 视频生成工作流执行 | FastAPI 后端 | 是，视频工作区依赖 |
| NAS 共享目录 | 图片/视频等历史归档 | FastAPI 后端 | 中，归档依赖 |
| Reports Service | 日报/半月报服务 | FastAPI 权限代理 | 中，日报页面依赖 |

---

## 2. 服务调用关系图

```text
Vue 前端
  -> FastAPI 主后端 /api/v1/**
    -> PostgreSQL
    -> Hermes Agent
    -> Image Agent
    -> FLUX2 本地服务
    -> Image Upload Service
    -> ComfyUI
    -> Teable
    -> NAS

Vue 前端
  -> Vite proxy /api/v1/reports/**
    -> Reports Service
```

### 关键理解

- 登录、用户、历史、模板、任务状态主要依赖 **PostgreSQL**。
- 智能体、Listing、分析类结果可能依赖 **Hermes Agent**。
- 文生图结果依赖 **Image Agent / FLUX2**。
- 生成图片能否长期访问依赖 **Image Upload Service / COS 持久化**。
- 视频能力依赖 **ComfyUI** 和本地工作流 JSON。
- 日报页先进入主 FastAPI 完成模块权限和人员映射校验，再由后端访问 **独立 Reports Service**。

---

## 3. 配置来源

后端配置主要来源：

- `apps/api/app/core/config.py`
- `apps/api/.env`
- `apps/api/.env.example`

前端代理配置来源：

- `apps/web/vite.config.ts`

### 重要安全说明

- 不要在文档中扩散真实 API Key。
- `.env` 可以放本地真实配置，但不要提交到仓库。
- 如果发现 `config.py` 或其他代码中存在硬编码密钥，应优先迁移到 `.env`。
- Codex 修改配置时，应保留变量名和默认开发值，但不要新增真实密钥。

---

## 4. PostgreSQL

## 4.1 职责

PostgreSQL 是当前 FastAPI 主后端的核心数据库，主要存储：

- 用户账号
- 登录相关数据
- 图片工作区任务
- 图片历史记录
- 图片文件夹
- 图片队列任务
- 视频生成历史
- Prompt / 图片模板
- Listing 工作流与步骤
- 管理后台数据

## 4.2 配置项

| 配置项 | 说明 |
|---|---|
| `DATABASE_URL` | SQLAlchemy 使用的数据库连接串 |

默认开发形式类似：

```text
postgresql://user:password@host:port/database
```

## 4.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/db/session.py` | 数据库连接、Session、初始化 |
| `apps/api/app/main.py` | 启动时调用 `init_db()` |
| `apps/api/app/models/*` | SQLAlchemy 模型 |

## 4.4 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| 后端启动失败 | 数据库连不上 | 检查 `DATABASE_URL`、PostgreSQL 是否启动 |
| 登录失败 / 创建管理员失败 | 用户表未初始化或连接失败 | 看后端启动日志和 `scripts/create_admin.py` 输出 |
| 历史/模板为空或报错 | 表结构缺失或迁移未执行 | 检查 `models` 与 `sql/` 脚本 |
| 写入任务失败 | 数据库权限或字段不匹配 | 看 SQLAlchemy 异常 |

## 4.5 注意事项

- 当前项目启动时会初始化数据库，但不等于完整迁移系统。
- `apps/api/sql/` 下存在补充 SQL，需要根据功能判断是否手动执行。
- 修改模型字段时，要同步关注前端展示、schema 和旧数据兼容。

---

## 5. Teable

## 5.1 职责

Teable 是业务协作数据底座，主要用于：

- 承载部分运营数据
- 承载任务流转数据
- 作为业务人员可见、可编辑的数据界面
- 后续和 n8n / Dify / AI 工作流形成业务闭环

当前代码中 Teable 已有轻量封装，但不是所有页面都直接依赖它。

## 5.2 配置项

| 配置项 | 说明 |
|---|---|
| `TEABLE_BASE_URL` | Teable 服务地址，不建议带尾斜杠 |
| `TEABLE_API_KEY` | Teable Open API Key |

## 5.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/integrations/teable.py` | Teable Open API 轻量封装 |
| `apps/api/app/core/config.py` | Teable 配置定义 |

## 5.4 调用方式

封装函数：

```text
teable_request(method, path, payload, base_url?, api_key?, timeout_sec?)
```

内部会：

- 拼接 `TEABLE_BASE_URL + path`
- 使用 `Authorization: Bearer <TEABLE_API_KEY>`
- 发送 JSON 请求
- 将 HTTP / 网络错误包装为 `TeableError`

## 5.5 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| `TEABLE_API_KEY 未配置` | `.env` 缺少 key | 补充 `TEABLE_API_KEY` |
| `Teable HTTP 401/403` | key 无效或权限不足 | 检查 token 权限 |
| `Teable 连接失败` | 地址不通或服务未启动 | 检查 `TEABLE_BASE_URL` 与网络 |
| 数据字段缺失 | Teable 表结构与代码预期不一致 | 对照表字段与业务逻辑 |

---

## 6. Hermes Agent

## 6.1 职责

Hermes Agent 是通用智能体 / LLM 推理服务，主要用于：

- `/agent` 页面聊天
- 白名单动作识别
- Listing 相关生成/分析能力
- 评论、关键词、Rufus 等分析链路中的模型推理
- 市场调研异步任务：运营调研调用 `market-operations-research`，选品调研调用 `market-analysis`

## 6.2 配置项

| 配置项 | 说明 |
|---|---|
| `HERMES_AGENT_BASE_URL` | Hermes Agent OpenAI-compatible API 地址 |
| `HERMES_AGENT_API_KEY` | 访问密钥，可为空但取决于上游服务配置 |
| `HERMES_AGENT_MODEL` | 模型名，默认类似 `hermes-agent` |
| `HERMES_AGENT_TIMEOUT_SECONDS` | 调用超时时间 |
| `MARKET_RESEARCH_TIMEOUT_SECONDS` | 市场调研任务专用超时，默认 1800 秒 |
| `MARKET_RESEARCH_ARTIFACT_DIR` | 市场调研 Excel/Markdown 报告目录，默认 `./data/market-research` |
| `MARKET_RESEARCH_UPLOAD_DIR` | FastAPI 保存市场原始上传文件的受控目录 |
| `MARKET_RESEARCH_HERMES_UPLOAD_DIR` | 同一共享上传目录在 Hermes Linux 主机上的挂载路径；跨主机上传必须配置 |
| `MARKET_RESEARCH_HERMES_ARTIFACT_DIR` | Hermes 返回的远端产物根目录，默认 `/home/leping/.hermes/artifacts` |
| `MARKET_RESEARCH_ARTIFACT_MIRROR_DIR` | Hermes 产物根目录在 FastAPI 主机上的只读共享映射 |
| `MARKET_RESEARCH_COS_ENABLED` | 是否开启市场调研私有 COS 传输，默认 `false` |
| `MARKET_RESEARCH_COS_SERVICE_BASE_URL` | 内网 COS Upload Service 地址 |
| `MARKET_RESEARCH_COS_INTERNAL_TOKEN` | FastAPI 访问 COS 内部接口的令牌，仅放 `.env` |
| `MARKET_RESEARCH_COS_URL_TTL_SECONDS` | Hermes 临时 GET/PUT URL 有效期，默认 7200 秒 |
| `MARKET_RESEARCH_COS_REQUEST_TIMEOUT_SECONDS` | FastAPI 上传/验证 COS 的超时 |
| `MARKET_RESEARCH_COS_TRUST_ENV_PROXY` | 是否读取本机代理环境变量，默认 `false` |

## 6.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/integrations/hermes_agent.py` | Hermes 调用封装 |
| `apps/api/app/api/v1/endpoints/agent.py` | Agent 页面接口入口 |
| `apps/api/app/services/hermes_validation.py` | Hermes 结果校验相关逻辑 |
| `apps/api/app/services/listing_analysis_service.py` | Listing 分析可能间接依赖 Hermes |
| `apps/api/app/services/market_research_service.py` | 创建后台任务、构造 Skill 输入并持久化结果 |
| `apps/api/app/services/market_research_contract.py` | 校验两阶段状态、产物类型和最终缺失单元格审计 |
| `apps/api/app/services/market_research_artifacts.py` | 映射并校验 Hermes 生成的 Excel/Markdown 原始产物 |
| `apps/api/app/services/market_research_uploads.py` | 上传文件安全校验、归档、归属验证与跨主机路径映射 |
| `apps/api/app/integrations/market_research_cos.py` | 请求临时签名、上传输入、验证 COS 报告和生成下载 URL |

新链路使用与公开图片桶隔离的私有 COS Bucket。COS Upload Service 保管长期密钥，FastAPI 仅持有内网服务令牌，Hermes 仅获得当前任务的短期签名 URL。后端从 COS 读回实际产物并校验大小与 SHA-256 后才标记任务完成。数据库不保存签名 URL。

旧共享目录链路仅用于过渡和旧任务下载；两条链路都不允许用 JSON/占位内容生成兜底报告。

## 6.4 上游接口约定

当前封装按 OpenAI Chat Completions 风格调用：

```text
POST {HERMES_AGENT_BASE_URL}/chat/completions
```

请求体大致结构：

```json
{
  "model": "hermes-agent",
  "messages": [
    { "role": "system", "content": "..." },
    { "role": "user", "content": "..." }
  ],
  "stream": false
}
```

返回解析优先读取：

```text
choices[0].message.content
```

如果不是标准格式，会 fallback 读取：

- `reply`
- `content`
- `text`
- `answer`

## 6.5 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| Agent 页面调用失败 | Hermes 地址不可达 | 检查 `HERMES_AGENT_BASE_URL` |
| HTTP 401/403 | API Key 错误 | 检查 `HERMES_AGENT_API_KEY` |
| 返回内容为空 | 上游模型异常或返回格式变更 | 看原始 response |
| JSON 解析失败 | 模型返回了非严格 JSON | 看 `repair_json` 和调用提示词 |
| Listing 分析结果为空 | Hermes 返回非预期结构 | 看 service 层是否吞掉了解析异常 |
| 市场调研长时间停在 running | Skill/MCP 耗时、Hermes 网关不可达或进程中断 | 检查 Hermes 与 MCP 日志、任务错误字段和服务进程 |
| 选品任务提示 skill 不存在 | Hermes 尚未安装或未 reload `market-analysis` | 在 Hermes 上确认 skill 清单并执行 reload |

## 6.6 注意事项

- 不要随意修改 Hermes 返回解析逻辑，否则可能影响多个业务模块。
- 如果要让模型返回结构化数据，要增强 Prompt 和后端 JSON 校验。
- 白名单动作集合在 `WHITE_LIST_ACTIONS` 中定义。
- 运营调研依赖 Hermes 上的 `market-operations-research`、SellerSprite MCP 和 Xiyou MCP；选品调研依赖 `market-analysis`。
- API Key 只通过 `.env` 中的 `HERMES_AGENT_API_KEY` 注入，文档与源码不得记录真实值。

---

## 7. Image Agent

## 7.1 职责

Image Agent 是外部文生图任务服务，主要用于：

- 提交图片生成任务
- 轮询图片生成结果
- 返回临时或公开图片 URL

它是图片工作区的上游生成服务之一。

## 7.2 配置项

| 配置项 | 说明 |
|---|---|
| `IMAGE_AGENT_BASE_URL` | Image Agent API 根地址 |
| `IMAGE_AGENT_API_KEY` | Image Agent 密钥 |
| `IMAGE_AGENT_MODEL` | 模型名配置，实际代码中也有固定主备模型 |
| `IMAGE_AGENT_TIMEOUT_SECONDS` | 提交任务超时 |
| `IMAGE_AGENT_POLL_TIMEOUT_SECONDS` | 单次轮询超时 |
| `IMAGE_AGENT_POLL_INTERVAL_SECONDS` | 轮询间隔 |
| `IMAGE_AGENT_POLL_MAX_ATTEMPTS` | 最大轮询次数 |
| `IMAGE_AGENT_TOTAL_WAIT_TIMEOUT_SECONDS` | 总等待上限 |

## 7.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/integrations/image_agent.py` | Image Agent 调用、轮询、结果解析 |
| `apps/api/app/services/image_generation.py` | 图片生成业务编排 |
| `apps/api/app/api/v1/endpoints/image_workspace.py` | 图片工作区任务接口 |

## 7.4 上游接口约定

当前代码调用模式：

```text
POST {IMAGE_AGENT_BASE_URL}/task/submit
GET  {IMAGE_AGENT_BASE_URL}/task/{task_id}
```

提交 payload 大致结构：

```json
{
  "model": "gpt-image-2",
  "input": {
    "prompt": "...",
    "quality": "auto",
    "size": "auto",
    "n": 4
  }
}
```

纯文生图不发送 `images` 字段；存在参考图时才发送 `"images": ["https://..."]`。

任务状态预期：

- `completed`
- `failed`
- 其他状态视为继续等待
- 超过配置上限视为 `timeout`

结果 URL 解析会尝试从以下字段递归提取：

- `outputs`
- `data`
- `url`
- `image_url`
- `image`
- `src`
- `images`
- `image_urls`
- `output`

## 7.5 主备模型

当前代码中存在主备模型：

| 类型 | 模型 |
|---|---|
| 主模型 | `gpt-image-2` |
| 备选模型 | `gpt-image-2-dev` |

尺寸输入会先统一为 `宽x高` 格式，支持将 `X`、`×`、`*` 等分隔符规范化为 `x`。

- 尺寸满足 `gpt-image-2` 约束时，先调用主模型，失败后尝试备选模型。
- 尺寸不满足主模型约束但格式有效时，跳过主模型并直接调用 `gpt-image-2-dev`，避免等待必然失败的上游任务。
- 格式错误、最大边超过 3840px 或总像素超过 8,294,400 时，在调用上游前直接拒绝请求。

## 7.6 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| `Image agent API key is empty` | 没配 `IMAGE_AGENT_API_KEY` | 检查 `.env` |
| submit 缺少 task id | 上游返回格式变化 | 看 submit 原始返回 |
| 轮询超时 | 生成时间超过配置上限 | 调整 poll 参数或看上游负载 |
| completed 但无图片 | 上游 outputs 格式变化 | 调整 `_extract_image_urls` |
| HTTP 401/403 | key 无效或权限不足 | 检查 key |
| GET 轮询出现 WinError 10054 / connection reset | 上游临时关闭连接 | GET 自动重试最多 5 次；状态仍不确定时不重复提交兜底任务 |
| 生成慢 | 上游模型排队或图片数量过多 | 降低 `n` 或延长等待 |

## 7.7 注意事项

- 不要把“任务提交成功”当作“生成成功”。
- 不要把“生成成功”当作“图片已持久化成功”。
- 如果图片 URL 是临时链接，必须经过 Image Upload Service 持久化。

---

## 8. FLUX2 本地服务

## 8.1 职责

FLUX2 是本地图片生成服务，当前代码中作为另一条图片生成链路存在。

主要能力：

- 提交本地图片生成请求
- 取消正在进行的任务
- 返回本地文件访问 URL

## 8.2 配置位置

当前 FLUX2 地址在代码中硬编码，位于：

- `apps/api/app/integrations/image_agent.py`

相关常量：

| 常量 | 作用 |
|---|---|
| `FLUX2_API_URL` | 生成接口 |
| `FLUX2_CANCEL_URL` | 取消接口 |
| `FLUX2_FILE_BASE_URL` | 本地文件访问基地址 |

## 8.3 上游接口约定

当前生成接口：

```text
POST http://...:7866/predict
```

取消接口：

```text
POST http://...:7866/cancel
```

生成 payload 大致是 Gradio/自定义服务风格：

```json
{
  "data": ["prompt", "image_data", 1024, 1024, 28, 3.5, -1, 1],
  "job_id": "optional"
}
```

## 8.4 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| `FLUX2 connection failed` | 本地服务未启动或端口不通 | 检查 FLUX2 服务 |
| 返回 no images | 返回结构变化或生成失败 | 看原始 raw response |
| 取消失败 | job_id 不匹配或服务不支持 | 看 cancel 返回状态 |
| 参考图下载失败 | 图片 URL 不能被后端访问 | 检查源图可访问性 |

## 8.5 注意事项

- FLUX2 当前配置不在 `.env` 中，后续建议迁移到环境变量。
- 其返回路径需要转换为可访问 URL，相关逻辑在 `_build_flux2_url`。

---

## 9. Image Upload Service

## 9.1 职责

Image Upload Service 用于将图片持久化到统一存储，当前主要承担：

- 下载上游临时图片 URL
- 以 multipart/form-data 上传图片文件
- 返回 COS 或公开访问 URL

这是图片“长期可访问”的关键服务。

## 9.2 配置项

| 配置项 | 说明 |
|---|---|
| `IMAGE_UPLOAD_BASE_URL` | 图片上传服务地址 |
| `IMAGE_UPLOAD_TIMEOUT_SECONDS` | 下载/上传超时时间 |

Linux Docker 部署中，上传服务作为 `cos-upload` Compose 服务运行，API 地址固定为
`http://cos-upload:8899`。该容器不映射宿主机端口，COS 凭据和内部鉴权令牌只从
`deploy/linux/.env` 注入。Windows 的 `8899` 服务仅供 Windows 本地开发使用。

## 9.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/integrations/image_upload.py` | 下载源图并上传持久化 |
| `apps/api/app/services/image_generation.py` | 图片生成后调用持久化逻辑 |
| `apps/api/app/api/v1/endpoints/image.py` | 前端直接上传图片入口 |
| `apps/api/app/api/v1/endpoints/video.py` | 视频页参考图可能复用图片上传接口 |

## 9.4 上游接口约定

当前上传接口：

```text
POST {IMAGE_UPLOAD_BASE_URL}/upload
Content-Type: multipart/form-data
```

返回解析会尝试读取：

- `url`
- `public_url`
- `image_url`
- `data.url`
- `data.public_url`
- `data.image_url`

## 9.5 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| 图片生成成功但图库链接不是 COS | 上传服务失败 | 看 `storage_error_message` |
| HTTP 403 | 源图片防盗链/反爬/临时链接限制 | 看 source host 和 detail |
| `response did not contain public url` | 上传服务返回格式变化 | 调整返回解析 |
| 上传超时 | 文件过大或服务慢 | 调整超时或检查上传服务 |
| 连接失败 | 上传服务未启动或地址不通 | 检查 `IMAGE_UPLOAD_BASE_URL` |

Linux 生产排查时先检查 `cos-upload` 容器健康状态；不要把地址改回开发机 IP 作为
长期方案，否则 Windows 关机或 IP 变化会同时影响图片持久化和市场调研报告签名。

## 9.6 注意事项

- 这条链路经常被误判为“生图失败”。实际上可能是“生图成功，持久化失败”。
- 前端应展示 `storage_persisted`、`storage_retry_count`、`storage_error_message` 等字段辅助排查。

---

## 10. ComfyUI

## 10.1 职责

ComfyUI 是视频生成工作区的核心外部服务，用于执行本地视频生成工作流。

当前支持的 workflow 类型：

| workflow_type | 说明 |
|---|---|
| `text_to_video` | 文生视频 |
| `image_to_video` | 图生视频 |
| `start_end_frame_video` | 首尾帧视频 |
| `image_audio_video` | 图片语音合成视频 |

## 10.2 配置项

| 配置项 | 说明 |
|---|---|
| `COMFYUI_BASE_URL` | ComfyUI 服务地址 |
| `COMFYUI_TIMEOUT_SECONDS` | ComfyUI 调用超时时间 |

## 10.3 代码入口

| 文件 | 作用 |
|---|---|
| `apps/api/app/integrations/comfyui.py` | 构建、提交、查询 ComfyUI 工作流 |
| `apps/api/app/api/v1/endpoints/video.py` | 视频生成接口 |
| `apps/api/app/models/video_generation.py` | 视频历史模型 |
| `apps/api/app/schemas/video_generation.py` | 视频请求/响应 schema |

## 10.4 工作流文件

ComfyUI 工作流 JSON 会从以下目录读取：

```text
ai-amazon-agent/workflows/
```

或 fallback 到父级：

```text
../workflows/
```

当前预期文件名：

| workflow_type | 文件名 |
|---|---|
| `text_to_video` | `文生视频.json` |
| `image_to_video` | `图生视频.json` |
| `start_end_frame_video` | `首尾帧视频生成.json` |
| `image_audio_video` | `图片语音合成视频生成.json` |

## 10.5 上游接口约定

常用接口：

```text
POST {COMFYUI_BASE_URL}/prompt
POST {COMFYUI_BASE_URL}/upload/image
GET  {COMFYUI_BASE_URL}/history/{prompt_id}
```

## 10.6 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| `Workflow template not found` | 工作流 JSON 不存在 | 检查 `workflows/` 文件 |
| `ComfyUI connection failed` | ComfyUI 未启动或地址不通 | 检查 `COMFYUI_BASE_URL` |
| `ComfyUI HTTP 400/500` | 工作流节点或参数不匹配 | 看 ComfyUI 返回详情 |
| 参考图上传失败 | 图片 URL 不可下载或 upload 接口失败 | 看 `_download_bytes` 和 upload 错误 |
| 视频无结果 | history 中没有预期输出 | 看 ComfyUI history 原始返回 |

## 10.7 注意事项

- ComfyUI 工作流节点 ID 是硬编码映射，修改 JSON 后要同步修改 `build_workflow()`。
- 视频页面出错不一定是视频接口问题，也可能是参考图上传或工作流文件缺失。

---

## 11. NAS 共享目录

## 11.1 职责

NAS 用于历史归档，主要保存：

- 图片生成结果
- 视频生成结果
- 可能的原始任务资料或归档文件

## 11.2 配置项

| 配置项 | 说明 |
|---|---|
| `NAS_ARCHIVE_ENABLED` | 是否启用 NAS 归档 |
| `NAS_ARCHIVE_ROOT_PATH` | NAS 根目录 |
| `NAS_ARCHIVE_TIMEOUT_SECONDS` | 归档超时时间 |

## 11.3 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| 生成成功但归档失败 | NAS 不可访问 | 检查网络和共享路径 |
| 权限错误 | 当前运行用户无写入权限 | 检查 Windows/服务账号权限 |
| 路径不存在 | 根目录或子目录缺失 | 检查 `NAS_ARCHIVE_ROOT_PATH` |
| 归档超时 | NAS 慢或文件较大 | 调整超时或检查网络 |

## 11.4 注意事项

- NAS 归档失败不应等同于生成失败。
- 如果前端已经拿到 COS URL，NAS 失败通常只影响内部归档。

---

## 12. Reports Service

## 12.1 职责

Reports Service 是日报/半月报页面使用的独立报表服务。浏览器不再直接访问它，而是先进入主 FastAPI，由主 API 校验模块权限并把普通用户强制映射到本人日报人员。

当前页面：

- `apps/web/src/views/DailyReportView.vue`

主 API 代理：

- `apps/api/app/api/v1/endpoints/reports.py`

## 12.2 代理规则

当前开发环境代理：

```text
/api/v1/reports -> FastAPI 权限网关 -> 独立 Reports Service
```

普通用户的下载请求会被转换为指定 `report_person_name` 的预览下载；管理员可以下载完整报告。独立服务的 8001 端口不应直接暴露给员工网络。

## 12.3 页面接口

| HTTP | 接口 | 用途 |
|---|---|---|
| `GET` | `/api/v1/reports/persons` | 获取负责人列表 |
| `GET` | `/api/v1/reports` | 获取报告分页列表 |
| `GET` | `/api/v1/reports/{id}/preview` | 预览报告 |
| `GET` | `/api/v1/reports/{id}/download` | 下载报告 |

## 12.4 常见故障

| 表现 | 可能原因 | 排查方向 |
|---|---|---|
| 日报页其他功能正常但报表失败 | Reports Service 不在线 | 检查代理目标服务 |
| 404 | 代理路径或服务路由不匹配 | 检查 `vite.config.ts` |
| 下载失败 | report id 不存在或文件缺失 | 查报表服务日志 |
| 预览为空 | 负责人过滤或原文档缺失 | 检查 query 参数和服务返回 |

---

## 13. 故障定位总流程

遇到问题时，建议 Codex 按下面顺序判断，不要直接改代码：

```text
1. 前端页面是否正常发请求？
2. 请求是否到达 FastAPI 或 Vite 代理目标？
3. 后端 endpoint 是否进入？
4. service 层是否正常处理？
5. integration 层调用了哪个外部服务？
6. 外部服务是否在线、鉴权是否正确、返回格式是否符合预期？
7. 数据库/上传/归档是否写入成功？
8. 前端是否正确展示状态和错误信息？
```

---

## 14. 不同问题优先看哪个服务

| 问题类型 | 优先看 |
|---|---|
| 登录失败 | PostgreSQL、`auth.py`、`DATABASE_URL` |
| 用户管理失败 | PostgreSQL、`admin_users.py` |
| Agent 无响应 | Hermes Agent |
| Listing 生成/分析失败 | Hermes Agent、Listing services、Teable 数据 |
| 图片任务 502 | Image Agent 或 FLUX2 |
| 图片已生成但图库不稳定 | Image Upload Service、COS URL、PostgreSQL |
| 图片无法下载 / 403 | 源图片防盗链、Image Upload Service |
| 图片队列卡住 | Image Queue、Image Agent、数据库状态 |
| 视频生成失败 | ComfyUI、工作流 JSON、参考图上传 |
| 视频参考图上传失败 | `/api/v1/image/upload`、Image Upload Service |
| 日报页面失败 | Reports Service、Vite proxy |
| 归档失败 | NAS 共享目录权限/网络 |

---

## 15. 给 Codex 的修改建议

1. **不要把外部服务错误误判为前端 bug。**
2. **不要把图片生成成功误判为图片持久化成功。**
3. **不要随便更改上游协议字段。** 如果确实要改，要同时更新解析逻辑和文档。
4. **对超时类问题优先检查配置。** 不要直接增加无限等待。
5. **对 JSON 解析问题要保留原始响应。** 方便判断是模型输出问题还是解析器问题。
6. **对 ComfyUI 工作流要谨慎。** JSON 节点 ID 和代码中的参数注入强耦合。
7. **对 `.env` 和密钥要保守。** 文档写变量名，不写真实值。

---

## 16. 后续建议

建议继续补充：

1. `docs/data-models.md`
   - 图片任务表
   - 图片队列表
   - 视频历史表
   - Listing 工作流表
   - 用户表

2. `docs/troubleshooting.md`
   - 按错误码/错误文本整理排障 SOP
   - 例如 `ECONNRESET`、`502`、`403`、`timeout`、`Workflow template not found`

这两份补齐后，Codex 基本可以通过文档完成大部分维护定位。
