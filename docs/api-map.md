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
| `/login` | `LoginView.vue` | 登录 / 注册 / 重置密码 |
| `/workspace` | `WorkspaceView.vue` | 工作台导航页 |
| `/workspace/daily-report` | `DailyReportView.vue` | 日报 / 半月报中心 |
| `/workspace/review-insights` | `ReviewInsightsView.vue` | 评论洞察页 |
| `/workspace/text-to-image` | `TextToImageView.vue` | 文生图工作区 |
| `/workspace/text-to-image/gallery` | `TextToImageGalleryView.vue` | 图库 / 历史 / 文件夹 |
| `/workspace/admin-history` | `AdminHistoryView.vue` | 管理后台历史目录 |
| `/workspace/admin-history/folder/:folderId` | `AdminUserHistoryView.vue` | 管理后台历史详情（文件夹路由形式） |
| `/workspace/admin-history/:username` | `AdminUserHistoryView.vue` | 管理后台历史详情（用户名） |
| `/workspace/admin-users` | `AdminUsersView.vue` | 用户管理 |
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
- 注册普通用户
- 忘记密码 / 重置密码

**前端 API**

- `src/api/auth.ts`

**调用的函数**

- `login(username, password)`
- `register(username, password)`
- `forgotPassword(username, newPassword)`
- `fetchMe()`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `login` | `POST` | `/api/v1/auth/login` | `auth.py` |
| `register` | `POST` | `/api/v1/auth/register` | `auth.py` |
| `forgotPassword` | `POST` | `/api/v1/auth/forgot-password` | `auth.py` |
| `fetchMe` | `GET` | `/api/v1/auth/me` | `auth.py` |

**备注**

- 登录成功后会回到首页，再由首页或路由后续进入业务页。

---

## 3.3 `WorkspaceView.vue`

**页面作用**

- 作为工作台入口页/导航页

**前端 API**

- 当前未见明确业务 API 依赖

**对应后端接口**

- 暂无直接接口映射

**备注**

- 更偏导航聚合页，如后续增加卡片统计，再补接口映射。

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

- 注意：开发环境下 `/api/v1/reports` 在前端代理中被转发到一个**单独报表服务**，不是当前 FastAPI 主服务直接承接。
- 代理定义见：`apps/web/vite.config.ts`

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
- 编辑用户名/密码/状态/权限
- 删除用户

**前端 API**

- `src/api/adminUsers.ts`

**调用的函数**

- `fetchAdminUsers()`
- `updateAdminUser(userId, payload)`
- `deleteAdminUser(userId)`

**对应后端接口**

| 前端函数 | HTTP | 后端接口 | 后端模块 |
|---|---|---|---|
| `fetchAdminUsers` | `GET` | `/api/v1/admin/users` | `admin_users.py` |
| `updateAdminUser` | `PATCH` | `/api/v1/admin/users/{userId}` | `admin_users.py` |
| `deleteAdminUser` | `DELETE` | `/api/v1/admin/users/{userId}` | `admin_users.py` |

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

---

## 5. 特殊链路说明

## 5.1 报表服务不是主 FastAPI 直接提供

`DailyReportView.vue` 使用的 `/api/v1/reports` 相关接口，在开发环境中通过 `vite.config.ts` 代理到单独的报表服务：

- `/api/v1/reports` -> `http://192.168.10.19:8001`

因此：

- 报表页报错，不一定是 `apps/api` 的问题
- 改报表页接口时，要先确认目标服务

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
