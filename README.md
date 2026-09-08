# ai-amazon-agent

`ai-amazon-agent` 是一个面向公司内部亚马逊业务场景的 AI 工作台项目，采用 **前后端分离** 架构，核心目标是把业务数据、AI Agent、Listing 生成、图片生成、视频生成、历史记录与后台管理整合到一个统一平台中。

这份 README 的目标不是给终端用户看，而是给 **Codex / 其他智能体 / 新接手开发者** 快速建立完整项目心智模型：

- 这个项目到底做什么
- 代码目录如何划分
- 前后端分别承担什么职责
- 依赖哪些外部服务
- 哪些链路最关键、最容易出问题
- 本地如何启动与调试
- 接手时优先看哪些文件

---

## 1. 项目定位

这个项目不是单一功能站点，而是一套内部 AI 业务平台。当前代码和文档反映出的主要能力包括：

1. **账号登录与后台管理**
2. **AI Listing / 亚马逊业务分析相关功能**
3. **通用 Agent 能力接入**
4. **文生图工作区**
5. **视频生成工作区**
6. **历史记录、模板管理、任务队列、图片持久化**

从仓库现状看，当前已经落地的重点更偏向两条主线：

- **AI 业务工作台主线**：登录、Listing、日报、广告优化、评论洞察、Agent 调用
- **AIGC 媒体工作区主线**：文生图、视频生成、模板、图库、队列、历史、存储归档

---

## 2. 仓库结构总览

```text
ai-amazon-agent/
├─ apps/
│  ├─ api/                    # FastAPI 后端
│  └─ web/                    # Vue 3 + Vite 前端
├─ backups/                   # 备份目录（预留/运行期数据）
├─ data/                      # 本地运行数据目录（预留）
├─ docker-compose/            # 外部依赖或部署相关编排目录
├─ docs/                      # 项目补充文档
├─ knowledge-base/            # 知识库资料目录（预留）
├─ models/                    # 模型目录（预留）
├─ prompts/                   # Prompt 模板目录（预留）
├─ workflows/                 # 工作流目录（预留）
├─ DESIGN.md                  # 设计规范文档
├─ README.md                  # 当前文档
├─ run-all.ps1                # Windows 一键启动脚本
└─ start-dev.bat              # Windows 开发启动脚本
```

### 结构理解建议

可以把整个仓库分成三层理解：

1. **产品代码层**：`apps/api`、`apps/web`
2. **AI/部署资源层**：`models`、`prompts`、`workflows`、`knowledge-base`
3. **环境与运维层**：`docker-compose`、`data`、`backups`

如果只是接手代码维护，优先聚焦：

- `apps/api`
- `apps/web`
- 根目录 `README.md`
- `docs/` 下的补充说明

---

## 3. 前后端职责划分

## 3.1 后端：`apps/api`

技术栈：

- `FastAPI`
- `SQLAlchemy`
- `Pydantic Settings`
- `PostgreSQL`
- 多个外部 AI / 业务服务集成

后端主要负责：

- 登录鉴权
- 用户与后台管理
- Listing / 日报 / 分析类接口
- Agent 能力统一封装
- 文生图任务调用与轮询
- 视频生成任务调用
- 模板、历史、图片队列管理
- 图片上传 / COS 持久化 / NAS 归档
- Teable / Hermes / ComfyUI / 外部 image agent 集成
- 管理员可查看市场调研 Skill，并以“只读基线 → 不可变草稿 → Diff/离线校验 → 任务排空 → 原子发布/reload/健康检查 → 可回滚版本”的方式维护规则；发布审计可同步为独立 GitHub PR

### 后端目录结构

```text
apps/api/
├─ app/
│  ├─ api/                    # 路由层
│  ├─ core/                   # 配置与安全
│  ├─ db/                     # 数据库初始化与会话
│  ├─ integrations/           # 外部服务适配层
│  ├─ models/                 # SQLAlchemy 模型
│  ├─ schemas/                # Pydantic 请求/响应模型
│  ├─ services/               # 业务逻辑层
│  └─ main.py                 # FastAPI 应用入口
├─ scripts/                   # 管理脚本，如创建管理员
├─ sql/                       # 补充 SQL 脚本
├─ requirements.txt           # Python 依赖
├─ .env / .env.example        # 环境变量
└─ run.py                     # 启动辅助入口（如有）
```

### 后端启动入口

后端入口是 `apps/api/app/main.py`，启动时会：

- 创建 FastAPI 应用
- 初始化数据库
- 注册 CORS
- 挂载 `/api/v1` 路由

关键点：

- 所有业务接口都挂在 `/api/v1`
- 启动时会执行 `init_db()`，因此模型变更可能影响建表行为

### 后端路由总表

根据当前路由注册，主要接口模块包括：

- `health`：健康检查
- `auth`：登录与身份
- `listing`
- `listing_workflows`
- `listing_analysis`
- `image`
- `image_history`
- `image_workspace`
- `image_queue`
- `template_management`
- `history_admin`
- `admin_users`
- `video`
- `agent`

这说明后端目前至少覆盖了以下业务域：

1. **认证与后台**
2. **Listing 相关业务**
3. **图片工作区全链路**
4. **视频生成功能**
5. **通用 Agent 调用能力**

---

## 3.2 前端：`apps/web`

技术栈：

- `Vue 3`
- `Vue Router`
- `Vite`
- `TypeScript`
- `xlsx`

前端主要负责：

- 登录与工作台界面
- 业务页面路由
- 调用后端 API
- 图片/视频/Listing 等工作区交互
- 历史记录和后台管理界面

### 前端目录结构

```text
apps/web/
├─ src/
│  ├─ api/                    # 前端请求封装
│  ├─ router/                 # 路由定义
│  ├─ views/                  # 页面级组件
│  ├─ App.vue
│  └─ main.ts
├─ package.json
└─ vite.config.ts
```

### 当前前端页面概览

`src/views` 中已存在的页面包括：

- `LoginView.vue`
- `HomeView.vue`
- `ListingView.vue`
- `ListingHistoryView.vue`
- `DailyReportView.vue`
- `AdOptimizerView.vue`
- `ReviewInsightsView.vue`
- `AgentView.vue`
- `WorkspaceView.vue`
- `TextToImageView.vue`
- `TextToImageGalleryView.vue`
- `VideoGenerationView.vue`
- `AdminHistoryView.vue`
- `AdminUserHistoryView.vue`
- `AdminUsersView.vue`

从这些视图名可以推断，前端信息架构已经覆盖：

- 登录
- 首页/工作台
- Listing 生成及历史
- 日报功能
- 广告优化
- 评论洞察
- Agent 对话/调用
- 图片工作区与图库
- 视频生成
- 管理后台

---

## 4. 关键业务链路

## 4.1 登录与后台管理链路

基础链路：

1. 前端登录页提交账号密码
2. 后端 `auth` 模块签发令牌或返回用户信息
3. 前端保存登录态
4. 管理后台页面调用 `admin_users` / `history_admin` 等接口

这条链路通常依赖最少，是判断“系统是否基本可用”的第一步。

---

## 4.2 Listing / 业务分析链路

根据代码命名与页面结构，Listing 方向至少包含：

- Listing 基础生成
- Listing 工作流
- Listing 分析
- 历史记录

可能的数据来源：

- 用户输入
- Teable
- 外部 AI Agent
- 模板或业务资料

建议接手时重点读这些后端文件：

- `app/api/v1/endpoints/listing.py`
- `app/api/v1/endpoints/listing_workflows.py`
- `app/api/v1/endpoints/listing_analysis.py`
- `app/services/listing_service.py`
- `app/services/listing_workflow_service.py`
- `app/services/listing_analysis_service.py`
- `app/integrations/hermes_agent.py`
- `app/integrations/teable.py`

---

## 4.3 文生图工作区链路

这是当前项目最关键、也最容易出现外部依赖问题的一条链路。

简化理解如下：

1. 前端提交文生图任务
2. 后端调用上游 `image agent`
3. 后端轮询任务结果
4. 获取上游返回的图片 URL
5. 后端调用图片上传服务进行持久化
6. 成功后写入图片历史 / 图库 / 队列状态
7. 如启用归档，再同步到 NAS

### 这一链路为什么复杂

因为它不是一次 RPC，而是串了多个异步外部步骤：

- 上游生图是否成功
- 轮询是否超时
- 返回格式是否稳定
- 图片 URL 是否可被服务端下载
- 上传服务是否可用
- COS 持久化是否成功
- NAS 是否可写

也就是说：

- **生成成功** 不等于 **持久化成功**
- **持久化成功** 不等于 **归档成功**

### 这条链路重点文件

- `app/api/v1/endpoints/image.py`
- `app/api/v1/endpoints/image_workspace.py`
- `app/api/v1/endpoints/image_history.py`
- `app/api/v1/endpoints/image_queue.py`
- `app/services/image_generation.py`
- `app/services/image_quota.py`
- `app/integrations/image_agent.py`
- `app/integrations/image_upload.py`

如果 Codex 需要修图片链路，优先从这些文件入手。

图片额度口径：GPT 图片按上游实际返回图片张数扣减，单次默认 1 张、最多 3 张；普通用户每月 50 张，`hxx`、`ysy`、`lcrzxh` 每月 100 张，管理员不限。旧的“按请求次数”当月记录会在用户下一次使用额度时，根据成功图片任务懒迁移为实际图片张数。

全局反馈与使用统计由 `product_analytics` 模型、接口和 `UsageTrackingMiddleware` 提供。管理员入口为 `/workspace/admin-analytics`，页面访问与 API 请求分别展示。

---

## 4.4 视频生成链路

视频功能入口在：

- `app/api/v1/endpoints/video.py`
- 前端 `VideoGenerationView.vue`

现有文档表明视频能力调用的是 **本地 ComfyUI 视频服务**，并与历史记录、模板管理等工作区能力结合。

相关关键集成文件：

- `app/integrations/comfyui.py`
- `app/schemas/video_generation.py`
- `app/models/video_generation.py`

这意味着视频功能整体风格与图片链路相似：

- 前端提交任务
- 后端调外部生成服务
- 轮询/接收结果
- 记录历史与状态

---

## 4.5 通用 Agent 链路

Agent 相关接口入口：

- `app/api/v1/endpoints/agent.py`

相关服务与校验：

- `app/integrations/hermes_agent.py`
- `app/services/hermes_validation.py`
- `app/services/rufus_service.py`
- `app/services/review_service.py`

项目中提到的 `Hermes Agent` 看起来是统一的大模型 / 智能体上游服务。后端的作用主要是：

- 统一配置 base URL / key / model
- 做鉴权与请求封装
- 在内部业务页面中稳定调用

---

## 5. 外部依赖与系统边界

本项目并不是“只启动前后端就能完整运行”的类型，而是明显依赖多个外部系统。

当前配置和文档中出现的主要依赖包括：

- `PostgreSQL`
- `Teable`
- `Hermes Agent`
- `Image Agent`
- `Image Upload Service`
- `ComfyUI`
- `NAS 共享目录`

### 各依赖大致职责

#### PostgreSQL
用于：

- 平台用户
- 管理后台数据
- 图片/视频/历史/模板等平台数据
- 可能的业务记录与状态表

#### Teable
用于：

- 承载部分业务数据
- 可能是运营、报表或任务状态的协作底座

#### Hermes Agent
用于：

- 通用 Agent / AI 业务接口能力
- Listing 或其他分析型任务的上游推理服务

#### Image Agent
用于：

- 文生图上游生成
- 任务提交与轮询

#### Image Upload Service
用于：

- 下载上游生成图片
- 上传并持久化到 COS 或统一存储

#### ComfyUI
用于：

- 本地图片或视频生成能力
- 尤其是视频工作区相关能力

#### NAS
用于：

- 最终媒体文件归档
- 内网共享存储

### 重要边界认识

对 Codex 来说，最关键的一点是：

> 很多问题不在前端，也不在 FastAPI 本身，而是外部服务不可用、配置错误、返回格式漂移、超时过短或存储链路失败。

因此做修改时，不要默认所有错误都来自业务代码。

---

## 6. 配置系统说明

后端配置集中在：

- `apps/api/app/core/config.py`
- `apps/api/.env`
- `apps/api/.env.example`

配置内容大致可分为几类：

1. **数据库与鉴权**
2. **CORS**
3. **Teable**
4. **Hermes Agent**
5. **Image Agent**
6. **Image Upload**
7. **NAS 归档**
8. **ComfyUI**

### 配置注意事项

- 不要把仓库里现存明文值视为安全值
- 接手后应优先检查 `.env` 是否适合当前环境
- 文档中可以写“需要哪些变量”，但不要在新文档里重复扩散敏感值

### 重点配置组

#### 基础运行
- `DATABASE_URL`
- `SECRET_KEY`
- `CORS_ORIGINS`

#### 业务数据/Agent
- `TEABLE_BASE_URL`
- `TEABLE_API_KEY`
- `HERMES_AGENT_BASE_URL`
- `HERMES_AGENT_API_KEY`
- `HERMES_AGENT_MODEL`

#### 图片链路
- `IMAGE_AGENT_BASE_URL`
- `IMAGE_AGENT_API_KEY`
- `IMAGE_UPLOAD_BASE_URL`
- 轮询/超时相关参数

#### 归档与视频
- `NAS_ARCHIVE_*`
- `COMFYUI_BASE_URL`

---

## 7. 本地开发启动

## 7.1 后端启动

进入后端目录：

```bash
cd apps/api
```

创建虚拟环境并安装依赖：

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

复制环境变量模板：

```bash
copy .env.example .env
```

邮箱验证码登录、邮箱绑定和验证码改密需要在 `apps/api/.env` 配置 SMTP。QQ 邮箱使用的是 SMTP 授权码，不是邮箱登录密码：

```dotenv
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
SMTP_USERNAME=your-account@qq.com
SMTP_PASSWORD=填写邮箱授权码
SMTP_FROM_EMAIL=your-account@qq.com
SMTP_USE_SSL=true
SMTP_USE_STARTTLS=false
```

真实邮箱和授权码只允许保存在 `.env`，不得提交到 Git。公开注册接口已移除，新账号由管理员在 `/workspace/admin-users` 创建。

初始化管理员：

```bash
python scripts/create_admin.py --username admin --password 你的密码
```

启动后端：

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

常用地址：

- API 根：`http://127.0.0.1:8000`
- 健康检查：`http://127.0.0.1:8000/api/v1/health`

---

## 7.2 前端启动

进入前端目录：

```bash
cd apps/web
npm install
npm run dev
```

通常本地地址：

- `http://127.0.0.1:5173`

---

## 7.3 前端代理规则

前端代理定义在：

- `apps/web/vite.config.ts`

当前代理逻辑：

- `/api` -> `VITE_API_TARGET` 或默认 `http://127.0.0.1:8000`
- `/api/v1/reports` -> 主 FastAPI 权限网关，再由后端请求独立报表服务

这意味着：

1. 前端页面能打开，不代表 API 正常
2. `/api/v1/reports` 会先校验当前用户的报告模块权限和日报人员映射
3. 如果报表页面单独报错，要检查额外上游服务

---

## 8. 接手时建议优先阅读的文件

如果 Codex 需要快速理解项目，建议按以下顺序阅读：

### 第一层：入口与配置

1. `apps/api/app/main.py`
2. `apps/api/app/api/v1/router.py`
3. `apps/api/app/core/config.py`
4. `apps/web/vite.config.ts`
5. `apps/web/src/router/*`

### 第二层：核心业务域

#### 图片工作区
1. `apps/api/app/api/v1/endpoints/image_workspace.py`
2. `apps/api/app/services/image_generation.py`
3. `apps/api/app/integrations/image_agent.py`
4. `apps/api/app/integrations/image_upload.py`
5. `apps/web/src/views/TextToImageView.vue`
6. `apps/web/src/views/TextToImageGalleryView.vue`

#### 视频工作区
1. `apps/api/app/api/v1/endpoints/video.py`
2. `apps/api/app/integrations/comfyui.py`
3. `apps/web/src/views/VideoGenerationView.vue`

#### Listing / AI 业务
1. `apps/api/app/api/v1/endpoints/listing.py`
2. `apps/api/app/api/v1/endpoints/listing_workflows.py`
3. `apps/api/app/api/v1/endpoints/listing_analysis.py`
4. `apps/api/app/services/listing_workflow_service.py`
5. `apps/web/src/views/ListingView.vue`
6. `apps/web/src/views/ListingHistoryView.vue`

#### 通用 Agent
1. `apps/api/app/api/v1/endpoints/agent.py`
2. `apps/api/app/integrations/hermes_agent.py`
3. `apps/web/src/views/AgentView.vue`

### 第三层：数据模型与状态字段

- `apps/api/app/models/*`
- `apps/api/app/schemas/*`

当你需要改接口入参、返回值、数据库字段时，再深入到这层。

---

## 9. 高频问题与排查路径

## 9.1 页面能打开，但接口大量报错

优先检查：

1. 后端是否已启动
2. `.env` 是否完整
3. PostgreSQL 是否可连接
4. Vite 代理目标是否正确
5. 外部依赖是否在线

---

## 9.2 前端出现 `ECONNRESET`

通常含义：

- 请求已经发出
- 连接在代理或后端阶段被中断

常见原因：

- 后端重启
- 后端崩溃
- 上游接口超时导致连接断开

先看后端日志，不要先改前端页面。

---

## 9.3 图片任务返回 `502` 或长时间无结果

优先检查：

1. `image agent` 是否正常
2. 任务提交是否成功
3. 轮询超时参数是否过短
4. 上游返回格式是否变了
5. 后端 `detail` 与异常日志

---

## 9.4 图片生成成功，但图库链接仍是临时地址

这通常说明：

- 图片生成成功
- 但上传 / COS 持久化失败

应重点看：

- 持久化状态字段
- 上传服务是否可达
- 服务端下载原图是否被 403/防盗链拦截

---

## 9.5 视频任务异常

优先检查：

1. ComfyUI 服务是否在线
2. 工作流参数是否匹配当前模型
3. 返回结果格式是否与后端预期一致
4. 历史记录写入是否失败

---

## 9.6 Listing / Agent 结果异常

优先检查：

1. Hermes Agent 地址和模型名是否正确
2. 上游是否超时
3. 请求参数是否符合 Hermes 预期
4. 业务校验逻辑是否拦截
5. Teable 数据是否缺失或格式不匹配

---

## 10. Codex 修改代码时的注意事项

### 10.1 不要只看单文件

这个项目的大多数功能都至少横跨：

- 前端页面
- 前端 API 封装
- 后端 endpoint
- service
- integration
- schema / model

如果只改 endpoint 而不看 schema 或前端调用，容易造成联调断裂。

### 10.2 先判断问题属于哪一层

建议先分类：

1. **前端展示问题**
2. **前端请求问题**
3. **后端参数校验问题**
4. **后端业务逻辑问题**
5. **数据库问题**
6. **外部服务问题**
7. **存储归档问题**

### 10.3 对外部依赖要保守

当你修改：

- image agent 调用格式
- Hermes Agent 请求结构
- ComfyUI 接口参数
- 上传服务返回解析

要先确认当前代码约定，不要凭空改协议。

### 10.4 关注状态字段语义

尤其是图片/视频/队列/历史相关模型，通常会有：

- 任务状态
- 重试次数
- 存储状态
- 错误信息
- 归档状态

这些字段不仅影响数据库，也影响前端展示和后台排查。

---

## 11. 当前项目的现实情况

基于仓库内容，可以做以下判断：

1. 这是一个 **正在持续迭代的内部平台**，不是从零开始的模板项目
2. 业务和 AI 能力已经混合在一起，存在较多外部系统耦合
3. 图片/视频链路的复杂度高于普通 CRUD 功能
4. README 之外，根目录和 `docs/` 下还有一些项目规划与架构材料，可作为背景理解
5. 对智能体而言，最重要的不是“知道每个页面叫什么”，而是知道 **调用链在哪里、依赖边界在哪里、失败点在哪里**

---

## 12. 建议后续补充的文档

如果后续继续维护，建议补齐以下文档：

1. `docs/env.md`：环境变量逐项说明
2. `docs/api-map.md`：前后端接口映射表
3. `docs/image-pipeline.md`：文生图链路排障 SOP
4. `docs/video-pipeline.md`：视频链路排障 SOP
5. `docs/data-models.md`：核心数据表与状态字段说明
6. `docs/external-services.md`：所有上游服务地址、职责、超时策略与返回格式约定

---

## 13. 一句话总结给 Codex

> 这是一个以 `FastAPI + Vue 3` 为核心、强依赖外部 AI / 存储 / 业务服务的内部亚马逊 AI 工作台；接手时应优先建立“路由 -> service -> integration -> external service”的链路视角，尤其重点关注 **图片生成、视频生成、Listing/Agent 调用、持久化与归档** 这几条关键主线。
