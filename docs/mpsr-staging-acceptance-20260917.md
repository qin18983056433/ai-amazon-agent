# boundary4 Linux staging 验收

日期：2026-09-17。授权范围：原生 Linux 测试、staging 真实 COS 验收；不发布生产、不调用付费 MCP、不重跑历史任务。

## 当前结果

**本轮 staging 验收全部通过。** 原生 Linux Hermes 测试 52+13、后端 135 项全通过，无跳过。正常真实 COS 链路、基础负例、真实签名自然过期/部分上传负例均通过。

本轮是在现有 staging 基础上的**独立候选容器**验收，没有将旧 staging API 或生产 API 替换为候选版本。现有页面仍使用原服务；不能将本报告理解为已经生产发布。

## 部署来源与隔离

- staging Compose：`/home/leping/releases/ai-amazon-agent/272e767/staging/deploy/linux/compose.yaml`
- production Compose（API/COS）：`/home/leping/releases/ai-amazon-agent/272e767/production/deploy/linux/compose.yaml`
- 原 API Dockerfile：各自 build context 内的 `deploy/linux/api.Dockerfile`。
- 原 COS Dockerfile：各自 build context 内的 `deploy/linux/cos-upload.Dockerfile`。
- staging build context：`/home/leping/releases/ai-amazon-agent/272e767/staging`。
- staging COS 实际代码：`/app/app.py`；没有源码 bind mount。实查白名单已包含 `report.zip` 和原五个报告文件，无需修改 COS 服务。
- staging COS app.py SHA-256：`d7d03799712dcf890d333d956aae3626e237039591b4fd7864f08a494c2eaf06`。
- staging API 当前 COS 地址：`http://cos-upload:8899`，解析到 `172.24.0.2`，health 正常。验收没有使用 Windows `192.168.10.12:8899`。
- staging 与生产的 Skill Manager 共用 Hermes Skill 源目录，所以本轮没有对其进行发布/reload，也没有修改 Hermes Skill。

| 服务 | 验收前后相同容器 ID（短） | 相同 StartedAt（UTC） | 镜像 ID |
| --- | --- | --- | --- |
| staging API | a264f454a44b | 2026-09-15T00:38:28.123580506Z | sha256:f6ff42289438642502588bd603384bbe6bb443c1f4278b5896aba9b85cc5faac |
| staging COS | 5ee61f5cdd69 | 2026-09-15T00:38:25.21342658Z | sha256:da5e695c0df3127b413c54b2ab302b9aec6bf800bb4b188338373c071e67c0c9 |
| production API | d1eafd3515af | 2026-09-15T00:38:28.271419159Z | sha256:afc53b586e10c421a81af1256ee481f472a0fc8bc7d11d8d93bc37c449842b48 |
| production COS | f904d8d383c1 | 2026-09-15T00:38:25.221297389Z | sha256:4008e2911201bca66c2a3d77abeb1863ff1fe2f51839f3f02a88e1898d504bd2 |

候选镜像 `mpsr-staging-acceptance:boundary4-20260917`：

`sha256:7688db41f07861d75fd21e3c36300918f8187fbb5b5d614fda1fc5226b176392`

它以当前 staging 镜像为基线，只加入两份已在本地验收的文件，未从脏工作树打包整个应用，未合并协作者分支：

- `market_research_service.py`：`49899d04ae82a179cf7b016a93fdb8fd8b995d10fef6d859b1b0af13e7d77060`
- `market_product_selection_quality.py`：`a34ef6c9c6cbf4208cedf2d1abb7b8ef69f1e4722fc7c932d0f324a6588974c9`

离线容器使用 `--network none`；COS 容器只接入 staging 网络、不映射端口、不挂载生产数据。资源上限为 1.5 CPU / 768 MB，镜像只读。Token 从 staging 容器既有环境在进程内读取，没有硬编码、回显或写入验收报告。

## 原生 Linux 回归

| 套件 | 结果 |
| --- | --- |
| test_upload_binding.py | 52/52，通过，包含全部 7 项正式 Shell 入口用例 |
| test_response_artifact_manifest.py | 13/13，通过 |
| 应用 unittest discover | 135/135，通过 |
| 交付载荷哈希 | 124/124，测试前后未变；Hermes 原包 102 项未修改 |

首次后端回归的 5 个 errors 未掩盖：4 个来自隔离测试容器漏配 `SKILL_CATALOG_ROOT`，已补为现有部署的 `/app/hermes-skills`；1 个来自旧路由测试直接访问 FastAPI 私有包装对象的 `.path`。本地只将该测试改为构建 FastAPI 并检查公开 OpenAPI 路径，原断言“注册路由不存在，邮箱登录存在”保留。未改认证业务实现、未降级框架、未跳过测试。Windows 与 Linux 均重新通过 135 项。

## 真实 COS 正常链路

测试任务 ID：`mr-8e2082cafbb24b20a30b65848c37afb5`。它是验收标识，不是新增的用户市场调研记录，不写入线上任务数据库。

实际链路：staging presign → Hermes 原上传 helper PUT → upload_record → 原 finalizer → 后端 1.1 契约验证 → `/internal/artifacts/verify` → 签名 GET 下载。

| 对象 | PUT | GET | 字节数 | SHA-256 |
| --- | ---: | ---: | ---: | --- |
| reports/report.xlsx | 200 | 200 | 93262 | a3738adbd1b347ca604e1d46e9b9ada90565ef52409b07e38fd91a9ade231cdd |
| reports/report.zip | 200 | 200 | 40755 | 258a08f7cc65886a63fc196fac75ba0f1d93c602298ab69352e3f568607daf12 |

两份下载内容与本轮冻结文件、响应清单逐字节一致；远端 verify 通过。上传目标为 `xlsx + report_zip`，没有退回旧 xlsx+md。

基础负例全部通过：

- other.xlsx、路径穿越、URL 编码穿越、非法任务 ID → 400。
- 缺少 Token、错误 Token → 401。
- 错误 size、错误 SHA-256 → verify 409；实际后端验证函数拒绝完成。
- 无签名读取私有对象、篡改 GET 签名 → COS 403。
- raw.xlsx、cleaned.xlsx、review.xlsx、report.xlsx、report.md、report.zip 的 presign 回归均为 200；这些回归仅签名，没有额外上传旧阶段文件。

## 证据与边界

### 真实过期与任务状态门禁

负例 ID：`mr-d7033a3833ac4c7fb33bf0eb2ae30aae`。按现有服务的最短 300 秒 TTL，自然等待签名过期，未调整服务器时钟或放宽安全策略。

- XLSX PUT 200；ZIP 被 COS 拒绝，既有 helper 返回 `ARTIFACT_UPLOAD_URL_EXPIRED`。
- upload_record 如实保留第一份成功与第二份失败，`all_ok=false`。
- finalizer exit 1，完成文件不存在；ZIP 的签名 GET 为 404，证明失败对象未写入；XLSX 下载 SHA-256 一致。
- 使用实际 worker 与实际 COS verify、仅替换 DB/LLM：正确对象进入 completed，错误哈希/缺失 ZIP 进入 failed，均无重新排队。没有新增用户任务、没有调用真实 Hermes/付费 MCP。
- 首轮负例配方使用 60 秒，被服务 300 秒下限拒绝，未发生 PUT；修正测试参数后用新 ID 重跑通过。原失败日志保留，不计作产品缺陷。

真实 COS 共保留 **3 个新的测试对象**供审计：正常任务的 report.xlsx/report.zip，以及失败任务的 report.xlsx；未覆盖或删除任何历史对象。

### 归档与收尾

永久服务器归档：`/home/leping/staging-acceptance/mpsr-boundary4-20260917-TcDSHp/`，52 项文件哈希；另含清单本身。

本地证据压缩包：`C:/Users/Mayn/Desktop/AI开发/ops-mpsr-staging-20260917/acceptance-evidence.tar.gz`。

SHA-256：`704522a5f88a000d373d1521e80e273ab6505ab328330f8b989aef1b1668bd56`，下载后与远端一致，包内 52 项哈希复核通过。

归档保留两次失败的测试配方记录、最终 Linux 测试日志、实际上传记录、冻结清单、完成响应、样本文件、部署/代码备份和前后状态，未输出 Token、COS Secret 或完整签名 URL。原有 11 个服务均未重建/重启且保持健康。候选容器内的两份代码已导出并与本地源文件逐字节比对通过。

本轮 6 个已退出的临时测试/诊断容器在归档后定点移除；旧镜像、候选镜像、COS 对象及证据保留。删除的临时容器可以用保留的镜像与归档配方重建，不影响现有服务或数据。未清理此前被拒绝操作的 Hermes 临时目录或 pyc。

原始部署备份：`/tmp/mpsr_staging_accept_TcDSHp/baseline-backup/`，仅代码/Compose/Dockerfile，不包含密钥文件。

本轮完整工作目录：`/tmp/mpsr_staging_accept_TcDSHp/`；本机执行及脱敏日志：`C:/Users/Mayn/Desktop/AI开发/ops-mpsr-staging-20260917/`。

本次复用已冻结的报告样本与审计 fixture，只验证上传/完成/后端消费链路。未重跑市场统计、完整市场质量重算、MCP 或真实 Hermes 大模型会话；不能把传输验收说成重新完成了一次市场调研。

生产发布仍须另行确认。现有服务未被切换，因此本轮无生产回滚动作；原镜像和部署配置均保留，候选改动可在后续限定范围的发布中使用。后续生产发布应基于当时生产镜像重新核对两份补丁，不把整个 staging 镜像直接覆盖生产。
