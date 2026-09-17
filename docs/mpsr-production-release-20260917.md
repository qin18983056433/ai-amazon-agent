# 选品质量契约 1.1 生产发布

2026-09-17，用户授权顺序：先更新 GitHub，再发布线上。

## 结果

- 代码提交：`4d14e0bb92b3cadd4d54d47f474e48a47fa7d60c`。
- 仓库：`amazonAgent/leping`；分支：`integration/local-20260907`。先推送并用 ls-remote 核对提交，再连接生产发布。没有更新 main，没有合并协作者 new/skill 分支。
- 发布标签：`production-mpsr-v11-20260917`，指向上述代码提交。后续验收文档提交不改变该发布代码版本。
- 生产 API 已发布，启动时间 `2026-09-17T07:38:07.695669795Z`（北京时间 15:38:07）；健康状态 healthy。
- Windows 公网验证：首页 HTTP 200、标题 Ai-Amazon-Agent；`https://agent.csleping.com/api/v1/health` HTTP 200，`{"status":"ok"}`。
- Linux 源站网关首页和健康接口均正常。Linux 脚本直连公网得到 403，原因未在本次扩展调查；Windows 公网检查成功。浏览器自动化连接超时后不可用，本次没有验证登录后的 UI 操作，不将浏览器检查记作通过。

## 范围与测试

生产镜像只加入 Git 提交中的 `market_research_service.py` 和 `market_product_selection_quality.py`；以原生产镜像为基线，没有用整个 staging 镜像覆盖生产。前端、数据库模型、运行时环境、挂载、端口、COS、Hermes Skill、网关均未改动。

- 本地 Windows：135/135 测试通过。
- 生产候选镜像隔离测试：135/135，通过、0 跳过；网络关闭，临时 SQLite，不接生产数据库或 Hermes。
- 首次候选测试由于漏挂载 `scripts.verify_mpsr_release_bundle`，114 项中 1 个模块加载错误；补齐同一 Git 提交的测试辅助脚本后重跑通过。没有修改业务代码或忽略用例；初次失败日志保留。
- 先前 staging：真实 COS presign→PUT→GET→size/SHA→verify 及过期/部分上传、非法 key、鉴权等负例已通过，见 `mpsr-staging-acceptance-20260917.md`。
- 本次生产：合法 1.1 样本接受；期间冲突审计拒绝；现有 9 个 completed 历史任务可正常序列化读取；未登录任务/用户接口返回 401。
- 从生产 API 经 `http://cos-upload:8899` 重新 verify 并下载此前新建的验收 XLSX/ZIP，大小与 SHA-256 全部匹配；错误 SHA-256 被拒绝。本次没有额外上传 COS 对象。
- 生产 API 两份源码哈希与 Git blob 完全相同。第一份文件经 Git 统一为 LF，因此哈希不同于上一轮 Windows 混合换行工作文件；Linux 已针对最终 Git 字节重新测试，不将两种字节混为同一哈希。
- 实际 Hermes 10 个关键脚本、既有上传 helper 与 boundary4 包一致。运行时 SKILL.md 比交付包多了边界规则和禁止自动清理的说明，已只读核对；未修改、覆盖或 reload Skills。

没有重新运行市场统计/MCP/真实 Hermes 会话，没有创建或重跑用户任务。本次验证的是已冻结样本的契约和传输，不声称新完成一次市场调研。

## 部署证据

| 项目 | 旧版本 | 新版本 |
| --- | --- | --- |
| API 容器 ID | d1eafd3515affcbba36cdf61a9691ad9621ce41b04ab877647446466e2031eea | cc7da2099a5db846b01f0a182f9ae333fccaf0e65336c51b825e7e1f15868659 |
| image ID/digest | sha256:afc53b586e10c421a81af1256ee481f472a0fc8bc7d11d8d93bc37c449842b48 | sha256:72e2b11e74e7b58c377ebc59e570dc25e1b9629c8ddcdf701f67ba387512a93c |
| StartedAt UTC | 2026-09-15T00:38:28.271419159Z | 2026-09-17T07:38:07.695669795Z |

新镜像标签：`ai-amazon-agent-api:mpsr-v11-4d14e0b`；运行时 Compose 固定 image ID，避免同名标签漂移。

源码 SHA-256：

- `market_research_service.py`：`02b2a4a857aff5fd389a508626225180da8aba111093b11f4fe1cc072cbf27e4`
- `market_product_selection_quality.py`：`a34ef6c9c6cbf4208cedf2d1abb7b8ef69f1e4722fc7c932d0f324a6588974c9`

实际 Compose 组合（不得只运行第一份而丢掉版本覆盖）：

1. `/home/leping/releases/ai-amazon-agent/272e767/production/deploy/linux/compose.yaml`
2. `/home/leping/releases/ai-amazon-agent/4d14e0b/production-quality-v11/release.compose.json`

API 数据和 NAS 挂载仍指向原目录；没有创建空数据库或新数据目录。切换前确认市场、生图、批量任务、Listing 步骤和近期视频没有执行中任务，然后无限等待式 graceful stop（无强杀超时），仅 API `--no-deps --force-recreate`。整段切换和验收约 31 秒，不等同于精确停机时长。

切换前后所有市场任务 ID/状态/阶段/更新时间一致；启动日志无 Traceback、无任务自动恢复记录。另有 3 条 2026-05-20 的旧视频 running 记录，早于原容器启动，不是当前请求；未更改或重跑。其余 30 个运行容器的 ID、镜像和启动时间不变，均保持原健康状态（其中 10 个是本项目其他生产/staging 服务）。旧 staging API 未切换，本轮只发布生产 API。

## 备份、归档与回滚

服务器目录：`/home/leping/releases/ai-amazon-agent/4d14e0b/production-quality-v11/`。

- `backup/`：旧源码、Compose、Dockerfile、受限权限 `.env` 和 693159 字节的 PostgreSQL 逻辑备份 `production.pgdump`。目录权限 0700，环境/数据库备份 0600，只保存在服务器，不上传 GitHub。
- 旧镜像另保留标签 `ai-amazon-agent-api:rollback-before-4d14e0b`，未删除。
- `candidate-tests-v2.log`、`deployment-result.json`、`production-smoke.json`、`final-checks.json`、`deployment.log`、构建载荷及源码清单均保留。
- 本地执行和脱敏证据：`C:/Users/Mayn/Desktop/AI开发/ops-mpsr-production-20260917/`。
- 机器可读摘要：`verification/mpsr-production-release-20260917.json`。

如需回滚，先确认没有执行中的任务并平滑停止 API，再执行以下限定命令；不要操作其他服务，不要为代码回滚恢复数据库，以免丢失发布后的新数据：

```bash
docker compose -p ai-amazon-agent \
  -f /home/leping/releases/ai-amazon-agent/272e767/production/deploy/linux/compose.yaml \
  -f /home/leping/releases/ai-amazon-agent/4d14e0b/production-quality-v11/rollback.compose.json \
  up -d --no-deps --no-build --pull never --force-recreate api
```

回滚覆盖固定旧 image ID，之后验证容器 healthy 和网关 `/api/v1/health`。本轮没有触发回滚，也未演练破坏性数据库恢复。

独立待办：GitHub push 提示默认分支已有 11 项依赖告警（9 high、2 moderate）；本次未评估受影响版本或变更依赖，不能将该提示等同于本次候选镜像漏洞扫描结果。应另行安排依赖审计，避免扩大本次已验收补丁范围。
