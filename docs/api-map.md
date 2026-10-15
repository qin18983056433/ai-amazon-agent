# API Map

这份文档面向 **Codex / 其他智能体 / 新接手开发者**，用于快速建立“**前端页面 -> 前端 API 封装 -> 后端接口**”的映射关系。

目标不是替代接口文档，而是帮助你在改页面、查问题、补功能时，快速知道：

- 某个页面调用了哪些前端 API 文件
- 这些前端 API 最终请求哪些后端路由
- 哪些页面只是静态占位，暂时没有真实后端依赖
- 哪些链路会跨多个模块

---

## 1. 总体结构

项目 API 调用路径分为三层：

1. **前端页面层**：`apps/web/src/views/*.vue`
2. **前端请求封装层**：`apps/web/src/api/*.ts`
3. **后端接口层**：`apps/api/app/api/v1/endpoints/*.py`

可以用下面这个模式理解：

```text
View 页面
  -> src/api/*.ts
    -> /api/v1/**
      -> FastAPI endpoint
        -> service / integration / model
```

---

## 2. 路由总览

前端路由定义文件：

- `apps/web/src/router/index.ts`

当前主要页面路由如下：

| 前端路由 | 页面组件 | 说明 |
|---|---|---|
| `/` | `HomeView.vue` | 首页 / 工作台入口 |
| `/login` | `LoginView.vue` | 密码登录 / 邮箱验证码登录 / 邮箱验证码改密 |
| `/workspace` | `WorkspaceView.vue` | 工作台导航页 |
| `/workspace/account` | `AccountSettingsView.vue` | 用户绑定或更换邮箱 |
| `/workspace/visual` | `VisualWorkspaceView.vue` | 图片与视频工作台统一入口 |
| `/workspace/market-research` | `MarketResearchView.vue` | 市场调研分流页 |
| `/workspace/market-research/operations` | `MarketOperationsResearchView.vue` | 运营市场调研工作区 |
| `/workspace/market-research/product-selection` | `MarketProductSelectionView.vue` | 选品市场调研工作区 |
| `/workspace/daily-report` | `DailyReportView.vue` | 日报 / 半月报中心 |
| `/workspace/review-insights` | `ReviewInsightsView.vue` | 评论洞察页 |
| `/workspace/text-to-image` | `TextToImageView.vue` | 文生图工作区 |
| `/workspace/text-to-image/gallery` | `TextToImageGalleryView.vue` | 图库 / 历史 / 文件夹 |
| `/workspace/admin-history` | `AdminHistoryView.vue` | 管理后台历史目录 |
| `/workspace/admin-history/folder/:folderId` | `AdminUserHistoryView.vue` | 管理后台历史详情（文件夹路由形式） |
| `/workspace/admin-history/:username` | `AdminUserHistoryView.vue` | 管理后台历史详情（用户名） |
| `/workspace/admin-users` | `AdminUsersView.vue` | 用户管理 |
| `/workspace/admin-analytics` | `AdminAnalyticsView.vue` | 管理员查看用户×模块使用统计和反馈处理 |
| `/workspace/video-generation` | `VideoGenerationView.vue` | 视频生成工作区 |
| `/workspace/ad-optimizer` | `AdOptimizerView.vue` | 广告优化页 |
| `/agent` | `AgentView.vue` | 乐萍智能体 |
| `/listing` | `ListingView.vue` | Listing 工作台 |
| `/listing/history` | `ListingHistoryView.vue` | Listing 历史 |

---

## 3. 页面与接口映射

## 3.1 `HomeView.vue`

**页面作用**

- 首页展示
- 检查当前会话是否有效
- 决定按钮跳转逻辑

**前端 API**

- `src/api/auth.ts`

**调用的函数**

- `fetchMe()`
- `getToken()`
- `clearToken()`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchMe` | `GET` | `/api/v1/auth/me` | `auth.py` |

**备注**

- 首页本身不拉取业务数据，只做登录态确认。

---

## 3.2 `LoginView.vue`

**页面作用**

- 登录
- 邮箱验证码登录
- 邮箱验证码重置密码
- 公开注册只提示联系管理员，不再提供注册 API

**前端 API**

- `src/api/auth.ts`

**调用的函数**

- `login(username, password)`
- `requestEmailCode(email, purpose)`
- `loginWithEmail(email, code)`
- `forgotPassword(email, code, newPassword)`
- `fetchMe()`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `login` | `POST` | `/api/v1/auth/login` | `auth.py` |
| `requestEmailCode` | `POST` | `/api/v1/auth/email-code` | `auth.py` |
| `loginWithEmail` | `POST` | `/api/v1/auth/email-login` | `auth.py` |
| `forgotPassword` | `POST` | `/api/v1/auth/forgot-password` | `auth.py` |
| `fetchMe` | `GET` | `/api/v1/auth/me` | `auth.py` |

**备注**

- 新账号只能由管理员通过 `/api/v1/admin/users` 创建。
- SMTP 授权信息只从 `.env` 读取。

---

## 3.3 `WorkspaceView.vue`

**页面作用**

- 作为工作台入口页/导航页

**前端 API**

- `fetchMe()` 读取十个模块的访问权限

**对应后端接口**

- 暂无直接接口映射

**备注**

- 桌面端按 5×2 展示十个模块；未开发或无权限模块以暗色展示。

---

## 3.3.1 市场调研工作区

**页面作用**

- `MarketResearchView.vue` 负责在“市场调研-运营”和“市场调研-选品”之间分流。
- `MarketOperationsResearchView.vue` 创建多站点运营调研任务并轮询结果。
- `MarketProductSelectionView.vue` 创建单站点选品分析任务并轮询结果。

**前端 API**

- `src/api/marketResearch.ts`

**对应后端接口**

| HTTP | 后端接口 | 作用 | 后端模块 |
|---|---|---|---|
| `POST` | `/api/v1/market-research/uploads` | 上传并校验市场原始数据，返回当前用户可用的 `file_id` | `market_research.py` |
| `POST` | `/api/v1/market-research/operations/jobs` | 创建运营调研任务 | `market_research.py` |
| `POST` | `/api/v1/market-research/operations/jobs/{job_id}/continue` | 人工审核后继续运营调研，可提交修改后的文件 | `market_research.py` |
| `POST` | `/api/v1/market-research/product-selection/jobs` | 创建选品调研任务 | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs/{job_id}` | 查询本人任务状态与结果 | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs` | 查询本人任务历史 | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs/{job_id}/download/cleaned_xlsx` | 等待人工审核阶段下载清洗后的 Excel | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs/{job_id}/download/xlsx` | 下载最终 Excel 调研报告 | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs/{job_id}/download/md` | 下载 Markdown 调研报告 | `market_research.py` |
| `GET` | `/api/v1/market-research/jobs/{job_id}/download-link/{format}` | 校验任务归属后签发一次性 COS 下载地址 | `market_research.py` |

**调用链路**

```text
页面聊天区 -> marketResearch.ts -> 上传原始数据（可选）-> market_research endpoint
  -> 有文件：强制 cleaning_keywords -> Hermes action=clean -> cleaned_xlsx 上传私有 COS
  -> status=awaiting_review，后端和 Hermes 均停止后续调研
  -> 用户下载审核；回复继续执行或上传修改文件后调用 continue
  -> Hermes action=research_after_review -> SellerSprite / Keepa / 商品详情 / 视觉辅助模型
  -> 无文件：Hermes action=research 直接调研
  -> 最终中文 xlsx/md 上传到私有 COS
  -> 后端复核 status_cell_audit（无静默空白、四状态计数一致）
  -> COS 实物大小与 SHA-256 验证 -> 完成任务 -> 鉴权下载
```

**备注**

- 接口先返回 `202 Accepted`，耗时调研在后端线程池执行，前端按任务 ID 轮询。
- 上传文件但缺少 `cleaning_keywords` 时由请求模型直接返回 `422`，不会创建任务或调用 Hermes；`needs_input` 仅表示任务创建后的业务歧义。
- 每个用户只能读取自己创建的任务。
- 调研任务单次 Hermes 超时由 `MARKET_RESEARCH_TIMEOUT_SECONDS` 控制。
- 上传仅接受 `.xlsx/.csv`，单文件不超过 20MB、单任务最多 5 个；后端校验文件头、宏、外链、公式和 SHA-256，前端不接触服务器路径。
- COS 链路受 `MARKET_RESEARCH_COS_ENABLED` 控制，默认关闭；Hermes Skill 和私有 Bucket 部署完成后才开启。
- 下载接口先校验任务归属，再签发短期 COS GET URL；数据库不保存签名 URL。
- 等待审核阶段只允许下载 `cleaned_xlsx`；完成或部分完成阶段支持最终 `.xlsx` 与 `.md` 下载。所有文件只返回通过大小和 SHA-256 校验的 Hermes 原始产物。
- 运营调研最终响应必须包含 `status_cell_audit`；当前任务预期单元格的无解释空白必须为 0，四种缺失状态与 `summary.status_cell_counts` 必须一致。

---

## 3.4 `DailyReportView.vue`

**页面作用**

- 查看日报与半月报列表
- 按负责人筛选日报
- 预览报告内容
- 下载报告文件

**前端 API**

- 未单独封装在 `src/api/*.ts`
- 页面内直接 `fetch`
- 使用 `auth.ts` 的 `getToken()` 提供鉴权头

**直接请求的后端接口**

| HTTP | 后端接口 | 用途 | 说明 |
|---|---|---|---|
| `GET` | `/api/v1/reports/persons` | 获取负责人列表 | 日报筛选使用 |
| `GET` | `/api/v1/reports` | 获取报告分页列表 | `report_type/page/page_size` |
| `GET` | `/api/v1/reports/{id}/download` | 下载报告文件 | 下载完整 Markdown |
| `GET` | `/api/v1/reports/{id}/preview?person=...` | 预览指定负责人的报告内容 | 日报按人过滤预览 |

**后端模块**

- `/api/v1/reports` 由当前 FastAPI 的 `reports.py` 承接，再代理到独立报表服务。
- 普通用户的人员参数由后端强制使用账号的 `report_person_name`，不能由浏览器覆盖。

**备注**

- 这是一个特殊链路，不走 `src/api` 封装。
- 改这页时要同时看 Vite 代理和外部报表服务。

---

## 3.5 `ReviewInsightsView.vue`

**页面作用**

- 评论洞察展示页
- 当前更像占位/引导页

**前端 API**

- 无

**对应后端接口**

- 无直接调用

**备注**

- 当前主要通过按钮跳转到 `/agent`。
- 如果后续接真实评论洞察数据，可以优先复用 Listing 的评论分析接口，或新增专属 review-insights 接口。

---

## 3.6 `AdOptimizerView.vue`

**页面作用**

- 广告优化展示页
- 当前更像占位/引导页

**前端 API**

- 无

**对应后端接口**

- 无直接调用

**备注**

- 当前主要跳转到 `/agent`。
- 如后续要做真实广告优化，建议新增 `src/api/adOptimizer.ts`，不要继续把所有逻辑堆到页面中。

---

## 3.7 `AgentView.vue`

**页面作用**

- 乐萍智能体聊天页
- 支持白名单动作执行
- 可作为多个业务入口分发器

**前端 API**

- `src/api/agent.ts`

**调用的函数**

- `getAgentActionOptions()`
- `chatWithLepingAgent(message, action?)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `chatWithLepingAgent` | `POST` | `/api/v1/agent/chat` | `agent.py` |

**后端关联模块**

- `app/integrations/hermes_agent.py`
- `app/services/hermes_validation.py`

**备注**

- 这是“统一智能体入口”。
- 某些动作不会直接在当前页完成，而是通过对话返回结果或跳到其他业务页面。

---

## 3.8 `ListingView.vue`

**页面作用**

这是当前最复杂的业务页面之一，至少包含：

- 基础产品信息录入
- 评论分析
- Rufus 分析
- 关键词分析
- Listing 生成
- 工作流状态同步

**前端 API**

- `src/api/listing.ts`

**调用的函数**

- `previewKeywords(file)`
- `createListingWorkflow(payload)`
- `getListingWorkflow(workflowId)`
- `updateListingWorkflowStep(workflowId, stepName, payload)`
- `generateListing(payload)`
- `analyzeReviews(payload)`
- `analyzeReviewFile(form)`
- `analyzeRufus(payload)`
- `analyzeKeywords(payload)`
- `analyzeKeywordFile(form, context)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `previewKeywords` | `POST` | `/api/v1/listing/keywords/preview` | `listing.py` |
| `createListingWorkflow` | `POST` | `/api/v1/listing/workflows` | `listing_workflows.py` |
| `getListingWorkflow` | `GET` | `/api/v1/listing/workflows/{workflowId}` | `listing_workflows.py` |
| `updateListingWorkflowStep` | `POST` | `/api/v1/listing/workflows/{workflowId}/steps/{stepName}` | `listing_workflows.py` |
| `generateListing` | `POST` | `/api/v1/listing/generate` | `listing.py` |
| `analyzeReviews` | `POST` | `/api/v1/listing/review/analyze` | `listing_analysis.py` / `listing.py`（按后端实现） |
| `analyzeReviewFile` | `POST` | `/api/v1/listing/review/analyze-file` | `listing_analysis.py` / `listing.py` |
| `analyzeRufus` | `POST` | `/api/v1/listing/rufus/analyze` | `listing_analysis.py` |
| `analyzeKeywords` | `POST` | `/api/v1/listing/keywords` | `listing.py` / `listing_analysis.py` |
| `analyzeKeywordFile` | `POST` | `/api/v1/listing/keywords/analyze-file` | `listing.py` |

**后端关联模块**

- `app/api/v1/endpoints/listing.py`
- `app/api/v1/endpoints/listing_workflows.py`
- `app/api/v1/endpoints/listing_analysis.py`
- `app/services/listing_service.py`
- `app/services/listing_workflow_service.py`
- `app/services/listing_analysis_service.py`
- `app/services/review_service.py`
- `app/services/keyword_service.py`
- `app/services/rufus_service.py`
- `app/integrations/hermes_agent.py`

**备注**

- 这是典型的“多阶段业务工作台”。
- 改动时必须同时看：页面状态、前端 API、后端 workflow、分析服务。

---

## 3.9 `ListingHistoryView.vue`

**页面作用**

- 展示 Listing 工作流历史
- 查看详情
- 删除工作流
- 重新生成工作流

**前端 API**

- `src/api/listing.ts`

**高概率调用的函数**

- `listWorkflowHistory(page, pageSize)`
- `getListingWorkflow(workflowId)`
- `deleteListingWorkflow(workflowId)`
- `regenerateWorkflow(workflowId)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `listWorkflowHistory` | `GET` | `/api/v1/listing/workflows?page=...&page_size=...` | `listing_workflows.py` |
| `getListingWorkflow` | `GET` | `/api/v1/listing/workflows/{workflowId}` | `listing_workflows.py` |
| `deleteListingWorkflow` | `DELETE` | `/api/v1/listing/workflows/{workflowId}` | `listing_workflows.py` |
| `regenerateWorkflow` | `POST` | `/api/v1/listing/workflows/{workflowId}/regenerate` | `listing_workflows.py` |

**备注**

- 这页和 `ListingView.vue` 共用同一套工作流接口。

---

## 3.10 `TextToImageView.vue`

**页面作用**

这是图片工作区主页面，覆盖：

- 单次文生图任务
- 队列批处理
- 文本模板管理
- 图片模板管理
- 图片上传
- 额度查询
- 取消 flux 任务

**前端 API**

- `src/api/imageWorkspace.ts`
- `src/api/imageQuota.ts`
- `src/api/image.ts`
- `src/api/templateManagement.ts`
- `src/api/imageQueue.ts`

**主要调用函数与后端接口映射**

### A. 图片工作区任务

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `createImageJob` | `POST` | `/api/v1/image-workspace/jobs` | `image_workspace.py` |
| `cancelFluxJob` | `POST` | `/api/v1/image-workspace/flux/cancel` | `image_workspace.py` |
| `fetchImageQuota` | `GET` | `/api/v1/image-workspace/quota` | `image_workspace.py` / `image_quota.py` |

### B. 图片上传与参考图

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `uploadReferenceImages` | `POST` | `/api/v1/image/upload` | `image.py` |

新版优先使用两阶段 COS 直传：

- `POST /api/v1/image/uploads/presign`：按当前用户、文件名、类型和大小签发短期上传凭证。
- 浏览器直接 `PUT` 到 COS；最多两张并发，每张独立进度与失败边界。
- `POST /api/v1/image/uploads/complete`：校验用户绑定凭证，并由内部 COS 服务核对对象大小和类型后返回公共 URL。
- `/api/v1/image/upload` 继续作为逐文件兼容兜底，不再把最多五张图合并成一个长连接请求。
| `generateImagePrompt` | `POST` | `/api/v1/image/generate` | `image.py` |
| `listReferenceTemplates` | `GET` | `/api/v1/image/templates` | `image.py` |
| `createReferenceTemplate` | `POST` | `/api/v1/image/templates` | `image.py` |

### C. 模板管理

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `listPromptTemplates` | `GET` | `/api/v1/template-management/prompt-templates` | `template_management.py` |
| `createPromptTemplate` | `POST` | `/api/v1/template-management/prompt-templates` | `template_management.py` |
| `updatePromptTemplate` | `PATCH` | `/api/v1/template-management/prompt-templates/{id}` | `template_management.py` |
| `deletePromptTemplate` | `DELETE` | `/api/v1/template-management/prompt-templates/{id}` | `template_management.py` |
| `listImageReferenceTemplates` | `GET` | `/api/v1/template-management/image-templates` | `template_management.py` |
| `createImageReferenceTemplate` | `POST` | `/api/v1/template-management/image-templates` | `template_management.py` |
| `updateImageReferenceTemplate` | `PATCH` | `/api/v1/template-management/image-templates/{id}` | `template_management.py` |
| `deleteImageReferenceTemplate` | `DELETE` | `/api/v1/template-management/image-templates/{id}` | `template_management.py` |

### D. 队列批处理

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchImageTaskBatches` | `GET` | `/api/v1/image-queue/batches` | `image_queue.py` |
| `fetchImageTaskBatch` | `GET` | `/api/v1/image-queue/batches/{batchId}` | `image_queue.py` |
| `createImageTaskBatch` | `POST` | `/api/v1/image-queue/batches` | `image_queue.py` |
| `updateImageTaskBatch` | `PATCH` | `/api/v1/image-queue/batches/{batchId}` | `image_queue.py` |
| `controlImageTaskBatch` | `POST` | `/api/v1/image-queue/batches/{batchId}/control` | `image_queue.py` |
| `deleteImageTaskBatch` | `DELETE` | `/api/v1/image-queue/batches/{batchId}` | `image_queue.py` |

**后端关联模块**

- `app/api/v1/endpoints/image_workspace.py`
- `app/api/v1/endpoints/image.py`
- `app/api/v1/endpoints/template_management.py`
- `app/api/v1/endpoints/image_queue.py`
- `app/services/image_generation.py`
- `app/services/image_quota.py`
- `app/integrations/image_agent.py`
- `app/integrations/image_upload.py`

**备注**

- 这是全项目中外部依赖最多的一页之一。
- 任何图片问题都要区分：任务创建、上游生成、轮询、上传持久化、NAS 归档。
- GPT 图片额度按实际成功返回的图片张数统计，不按请求次数统计；单次默认 1 张、最多 3 张。
- `hxx`、`ysy`、`lcrzxh` 每月 100 张，其他普通用户每月 50 张，管理员不限制。

---

## 3.10.1 全局反馈与使用统计

**前端组件与页面**

- `components/FeedbackWidget.vue`：所有页面的侧边反馈入口，自动附带页面、模块、浏览器和视口上下文。
- `AdminAnalyticsView.vue`：管理员查看页面访问、API 请求和反馈处理状态。
- `src/api/productAnalytics.ts`：页面访问、反馈和管理员统计 API。

| 前端函数 | HTTP | 后端接口 | 作用 |
|---|---|---|---|
| `recordPageView` | `POST` | `/api/v1/analytics/usage/page-view` | 记录一次用户页面访问 |
| `submitFeedback` | `POST` | `/api/v1/analytics/feedback` | 提交问题、建议、吐槽或其他反馈 |
| `fetchAdminUsage` | `GET` | `/api/v1/analytics/admin/usage` | 按用户和模块汇总使用频率与 API 请求 |
| `fetchAdminFeedback` | `GET` | `/api/v1/analytics/admin/feedback` | 管理员查看反馈 |
| `updateFeedbackStatus` | `PATCH` | `/api/v1/analytics/admin/feedback/{id}` | 更新反馈处理状态 |

后端 `UsageTrackingMiddleware` 仅为已登录用户记录业务 API 请求，统计失败不得影响正常业务响应。数据按“用户 + 日期 + 模块”聚合，避免为每次视频轮询写入独立明细行。

---

## 3.11 `TextToImageGalleryView.vue`

**页面作用**

- 文件夹管理
- 查看图片工作区任务历史
- 查看旧版历史数据
- 移动/删除图片记录

**前端 API**

- `src/api/imageWorkspace.ts`
- `src/api/imageHistory.ts`

**对应后端接口**

### A. 文件夹与工作区任务

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `listImageFolders` | `GET` | `/api/v1/image-workspace/folders` | `image_workspace.py` |
| `createImageFolder` | `POST` | `/api/v1/image-workspace/folders` | `image_workspace.py` |
| `updateImageFolder` | `PATCH` | `/api/v1/image-workspace/folders/{id}` | `image_workspace.py` |
| `deleteImageFolder` | `DELETE` | `/api/v1/image-workspace/folders/{id}` | `image_workspace.py` |
| `listImageJobs` | `GET` | `/api/v1/image-workspace/jobs` | `image_workspace.py` |
| `getImageJob` | `GET` | `/api/v1/image-workspace/jobs/{id}` | `image_workspace.py` |
| `moveImageJob` | `PATCH` | `/api/v1/image-workspace/jobs/{id}` | `image_workspace.py` |
| `deleteImageJob` | `DELETE` | `/api/v1/image-workspace/jobs/{id}` | `image_workspace.py` |

### B. 旧版历史

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `listMyImageHistory` | `GET` | `/api/v1/image-history` | `image_history.py` |

**备注**

- 这页同时展示“新工作区任务历史”和“旧版 image_history”。
- 处理历史问题时要注意数据来源不是单一表。

---

## 3.12 `AdminHistoryView.vue`

**页面作用**

- 管理员查看用户历史目录
- 按用户名分组进入子页面

**前端 API**

- `src/api/imageHistory.ts`

**调用的函数**

- `fetchAdminHistoryGroups()`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchAdminHistoryGroups` | `GET` | `/api/v1/history/admin/groups` | `history_admin.py` |

---

## 3.13 `AdminUserHistoryView.vue`

**页面作用**

- 查看指定用户的历史记录卡片
- 查看记录详情
- 查看预览图 / 原始数据

**前端 API**

- `src/api/imageHistory.ts`

**调用的函数**

- `fetchAdminUserHistory(username, page, pageSize)`
- `fetchAdminRecordDetail(cardId)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchAdminUserHistory` | `GET` | `/api/v1/history/admin/users/{username}?page=...&page_size=...` | `history_admin.py` |
| `fetchAdminRecordDetail` | `GET` | `/api/v1/history/admin/records/{cardId}` | `history_admin.py` |
| `fetchUserHistoryBundle` | `GET` | `/api/v1/history/admin/users/{username}/legacy` | `history_admin.py` |

**备注**

- 当前页面代码主要用前两者。
- `fetchUserHistoryBundle` 是旧式兼容接口，当前页未见直接调用。

---

## 3.14 `AdminUsersView.vue`

**页面作用**

- 管理员查看用户列表
- 创建新账号
- 编辑用户名、邮箱、密码、启用状态、管理员权限、十个模块权限、日报人员和图片额度
- 停用用户
- 新增、重命名和删除用户组
- 批量配置用户组成员和十个模块权限

**前端 API**

- `src/api/adminUsers.ts`

**调用的函数**

- `fetchAdminUsers()`
- `createAdminUser(payload)`
- `updateAdminUser(userId, payload)`
- `deleteAdminUser(userId)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchAdminUsers` | `GET` | `/api/v1/admin/users` | `admin_users.py` |
| `createAdminUser` | `POST` | `/api/v1/admin/users` | `admin_users.py` |
| `updateAdminUser` | `PATCH` | `/api/v1/admin/users/{userId}` | `admin_users.py` |
| `deleteAdminUser` | `DELETE` | `/api/v1/admin/users/{userId}` | `admin_users.py` |
| `fetchAdminUserGroups` | `GET` | `/api/v1/admin/user-groups` | `admin_user_groups.py` |
| `createAdminUserGroup` | `POST` | `/api/v1/admin/user-groups` | `admin_user_groups.py` |
| `renameAdminUserGroup` | `PATCH` | `/api/v1/admin/user-groups/{groupId}` | `admin_user_groups.py` |
| `replaceAdminUserGroupMembers` | `PUT` | `/api/v1/admin/user-groups/{groupId}/members` | `admin_user_groups.py` |
| `replaceAdminUserGroupPermissions` | `PUT` | `/api/v1/admin/user-groups/{groupId}/permissions` | `admin_user_groups.py` |
| `deleteAdminUserGroup` | `DELETE` | `/api/v1/admin/user-groups/{groupId}` | `admin_user_groups.py` |
| `fetchFeaturePermissions` | `GET` | `/api/v1/admin/user-groups/permissions` | `admin_user_groups.py` |

**权限规则**

- 管理员始终拥有全部模块权限。
- 未纳入用户组管理的账号继续使用原有个人模块权限。
- 用户首次加入用户组后，按所在组模块权限的并集生效。
- 已纳入组管理的用户被移出所有组时为零模块权限，不会回退到全权限。

---

## 3.15 `VideoGenerationView.vue`

**页面作用**

- 视频生成主页面
- 支持多种 workflow 类型
- 模板管理
- 历史管理
- 上传参考图到 COS
- 下载视频文件

**前端 API**

- `src/api/video.ts`

**调用的函数**

- `generateVideo(payload)`
- `listVideoTemplates()`
- `createVideoTemplate(payload)`
- `deleteVideoTemplate(templateId)`
- `listVideoHistory()`
- `deleteVideoHistory(historyId)`
- `getVideoFileBlob(historyId)`
- `uploadImageToCos(file)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `generateVideo` | `POST` | `/api/v1/video/generate` | `video.py` |
| `listVideoTemplates` | `GET` | `/api/v1/video/templates` | `video.py` |
| `createVideoTemplate` | `POST` | `/api/v1/video/templates` | `video.py` |
| `deleteVideoTemplate` | `DELETE` | `/api/v1/video/templates/{templateId}` | `video.py` |
| `listVideoHistory` | `GET` | `/api/v1/video/history` | `video.py` |
| `deleteVideoHistory` | `DELETE` | `/api/v1/video/history/{historyId}` | `video.py` |
| `getVideoFileBlob` | `GET` | `/api/v1/video/download/{historyId}` | `video.py` |
| `uploadImageToCos` | `POST` | `/api/v1/image/upload` | `image.py` |

**后端关联模块**

- `app/api/v1/endpoints/video.py`
- `app/integrations/comfyui.py`
- `app/models/video_generation.py`

**备注**

- 视频页会复用图片上传接口来上传参考图。
- 所以视频问题有时会跨 `video.py` 和 `image.py`。

---

## 4. 前端 API 文件与后端 endpoint 对照表

| 前端 API 文件 | 主要后端前缀 | 主要对应 endpoint |
|---|---|---|
| `src/api/auth.ts` | `/api/v1/auth/*` | `auth.py` |
| `src/api/agent.ts` | `/api/v1/agent/*` | `agent.py` |
| `src/api/listing.ts` | `/api/v1/listing/*` | `listing.py` / `listing_workflows.py` / `listing_analysis.py` |
| `src/api/imageWorkspace.ts` | `/api/v1/image-workspace/*` | `image_workspace.py` |
| `src/api/imageQuota.ts` | `/api/v1/image-workspace/quota` | `image_workspace.py` / `image_quota.py` |
| `src/api/image.ts` | `/api/v1/image/*` | `image.py` |
| `src/api/imageQueue.ts` | `/api/v1/image-queue/*` | `image_queue.py` |
| `src/api/imageHistory.ts` | `/api/v1/image-history`、`/api/v1/history/admin/*` | `image_history.py` / `history_admin.py` |
| `src/api/templateManagement.ts` | `/api/v1/template-management/*` | `template_management.py` |
| `src/api/adminUsers.ts` | `/api/v1/admin/users*` | `admin_users.py` |
| `src/api/video.ts` | `/api/v1/video/*` | `video.py` |
| `src/api/marketResearch.ts` | `/api/v1/market-research/*` | `market_research.py` |

---

## 5. 特殊链路说明

## 5.1 报表服务通过主 FastAPI 权限代理提供

`DailyReportView.vue` 使用的 `/api/v1/reports` 相关接口先进入 FastAPI 权限网关，再由后端访问单独的报表服务：

- 浏览器 `/api/v1/reports` -> 主 FastAPI -> `REPORTS_SERVICE_BASE_URL`

因此：

- 报表页报错需要同时检查主 API 的用户映射和独立 Reports Service
- 独立服务端口不应直接暴露给普通员工

---

## 5.2 视频页面复用图片上传接口

视频生成页中的参考图上传并不走 `/api/v1/video/*`，而是复用：

- `POST /api/v1/image/upload`

这意味着：

- 视频页的上传失败，可能是 `image.py` 或上传服务问题
- 不是所有视频问题都在 `video.py`

---

## 5.3 图库页面同时读“新工作区任务”和“旧版历史”

`TextToImageGalleryView.vue` 会同时读取：

- `/api/v1/image-workspace/jobs`
- `/api/v1/image-history`

因此：

- 图库内容异常时，可能是两套数据结构差异导致
- 删改一处数据，不一定影响另一处展示

---

## 6. 页面改动时的建议排查顺序

如果 Codex 需要修改某个页面，建议按以下顺序定位：

1. 先看该页面 `.vue` 文件
2. 找它 import 的 `src/api/*.ts`
3. 看对应的 `/api/v1/**` 路径
4. 去 `apps/api/app/api/v1/endpoints/*.py` 找真正入口
5. 再继续看 `services/`、`integrations/`、`models/`、`schemas/`

简化成一句话：

> **先从页面看调用，再从 URL 找 endpoint，再往 service 和 integration 深挖。**

---

## 7. 建议后续补充

这份 API Map 已足够支持接手与排查，但后续建议继续补充两份文档：

1. `docs/data-models.md`
   - 核心数据表与字段说明
   - 尤其是图片/视频/工作流状态字段

2. `docs/external-services.md`
   - Hermes Agent、Image Agent、Image Upload、ComfyUI、Teable、报表服务的职责与接口边界

这样 Codex 在做改动时，不仅知道“调了哪个接口”，还知道“这个接口后面依赖哪个外部系统”。
# 管理员 Skill 透明化（第一期，只读）

- `GET /api/v1/admin/skills`：管理员查看市场调研 Skill、运作思路、职责、依赖和项目镜像版本。
- `GET /api/v1/admin/skills/{skill_name}`：管理员查看单个白名单 Skill 的文件目录。
- `GET /api/v1/admin/skills/{skill_name}/files/{file_path}`：管理员读取白名单 Skill 下的文本文件内容。
- 当前只允许 `market-operations-research` 与 `market-product-selection-research`；接口没有写入、发布或回滚能力。
- 第一阶段展示的是随项目版本发布的只读 Skill 镜像，不声明为 Hermes 主机实时版本。

## Skill 草稿与版本管理（第二期）

- `GET /api/v1/admin/skills/{skill_name}/versions`：创建/返回不可变初始基线及草稿版本历史。
- `POST /api/v1/admin/skills/{skill_name}/drafts`：基于文件 SHA-256 乐观锁保存新的 Markdown 草稿版本。
- `GET /api/v1/admin/skills/{skill_name}/drafts/{version_id}`：读取一个不可变草稿。
- `GET /api/v1/admin/skills/{skill_name}/drafts/{version_id}/diff`：比较草稿与当前项目镜像的统一 Diff。
- `POST /api/v1/admin/skills/{skill_name}/drafts/{version_id}/validate`：执行不调用 MCP 的离线安全与结构校验。
- 仅 `SKILL.md` 和 `references/*.md` 可编辑；脚本、YAML、XLSX、资源文件、密钥及 Hermes 配置不可通过网页修改。
- 草稿和初始基线存入 `SKILL_MANAGEMENT_ROOT`；Docker 默认 `/app/data/skill-management`，由现有 API 数据卷持久化。
- 第二期没有发布、删除或回滚接口，不修改 Hermes 正式目录，不执行 `/reload-skills`，不影响正在运行的市场调研任务。
- 离线校验包含：路径白名单、UTF-8/大小、Skill frontmatter 名称、相对引用存在性、疑似密钥扫描、内容哈希和源版本冲突检查。

## Skill 安全发布与回滚（第三期）

- `GET /api/v1/admin/skills/{skill_name}/runtime`：读取独立 Hermes Skill Manager 的活动版本、SHA、reload 和健康状态。
- `POST /api/v1/admin/skills/{skill_name}/publish`：重新校验草稿、关闭对应任务入口、确认任务排空后执行原子发布。
- `GET /api/v1/admin/skills/{skill_name}/runtime-versions`：读取不可变运行版本。
- `POST /api/v1/admin/skills/{skill_name}/rollback`：将指定不可变快照原子恢复为活动版本。
- `GET /api/v1/admin/skills/{skill_name}/releases`：读取发布/回滚审计记录。
- `POST /api/v1/admin/skills/{skill_name}/releases/{release_id}/sync-git`：可选地创建独立 `skill-release/*` 分支和面向 `main` 的 GitHub PR，不直接写主分支。

独立 Skill Manager 只管理两个市场调研 Skill，且只允许替换 `SKILL.md` 和 `references/*.md`。切换前后都校验树哈希；Hermes reload 或健康检查失败时自动恢复旧目录。每个市场调研任务记录本次执行实际使用的 Skill 名称、版本与 SHA。
