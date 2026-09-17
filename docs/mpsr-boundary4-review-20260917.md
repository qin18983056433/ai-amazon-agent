# boundary4 下载包独立复核

> 后续状态：已获授权并完成 Linux staging 实测，65 项 Hermes + 135 项后端全通过，真实 COS 上传/下载/verify 及签名过期负例通过。详见 `mpsr-staging-acceptance-20260917.md`。下文保留本轮早先 Windows 离线验证的范围与未验证项，不代表最新 staging 状态。生产仍未发布。

日期：2026-09-17。包：`mpsr-boundary4-20260917T062911Z`。

## 结论

上一轮四组上传/完成入口问题在本地可执行范围内已修复：独立控制流探测 11/11 通过。可进入**另行授权的 Linux staging 验收**，不能宣布生产已发布或真实 COS 已通过。

本轮只增加/更新本地复核脚本和证据，未修改下载包、应用业务代码、Hermes、生产服务、环境配置、数据库或密钥。没有付费 MCP 调用、真实 COS 请求、重新执行生产任务，也没有重试此前被拒的清理命令。测试仅使用新建临时目录和短时本机回环 HTTP 端点，端点随测试关闭。

## 实测证据

| 项目 | 本地实测结果 |
| --- | --- |
| 完整包哈希 | 102/102 匹配；测试前后完全一致；清单自身哈希亦留存 |
| 独立控制流探测 | 新包 11/11；同一探测器复跑旧包仍为 2/11，9 个旧缺陷仍可复现 |
| 包内上传绑定 Python 测试 | 45 通过；另 7 项 Shell 测试显式 skipped，不计入通过 |
| 包内清单测试 | 13/13 通过 |
| 总计包内可执行测试 | 58 通过，0 失败，0 错误，7 skipped |
| 本地应用完整 unittest | 135/135 通过，exit 0 |
| 消费者离线联调 | 真实 helper → 回环 HTTP PUT → Hermes finalizer/响应校验 → 当前后端 1.1 契约校验，通过 |
| 真实 COS/Linux Shell 全链路 | 未执行；仍需 staging |

上一轮四组问题：首次完成使用已验证任务 ID；严格目标集合与任务归属；两份文件先全量预检再第一次 PUT；异常退出不保留可误用 completed。本次负例均按预期阻断。探测器未放松断言，仅将正常目标 MIME 对齐当前契约，并在新版本提供必需的 `--validator-exit 0`；旧版本不传该新参数。

机器证据：

- `verification/mpsr-boundary4-local-probes-20260917.json`
- `verification/mpsr-boundary4-local-review-20260917-v2.json`（本轮权威的本地适配后复跑；含逐例日志、7 项跳过原因、102 项哈希及回环接收字节校验）
- `verification/mpsr-boundary4-local-review-20260917.json`（保留的早先本地测试框架编码失败记录；39 通过、19 errors、7 skipped，未隐去；被 v2 复跑取代）

注意：上述本地 v2 文件名与 Hermes 包内历史 dry-run v2 无关。Hermes 的日志仍以其 **dryrun-v3.out** 为权威，superseded-v2 只作历史记录，不当作当前失败或成功证据。

## Windows 环境限制与处理

首次直接运行未经改动的 52 项上传绑定测试：46 通过、6 失败。

- 4 项涉及 Linux Bash 入口，在当前 Git Bash/Python3/POSIX 工具环境中不能正确执行。没有把命令缺失误报成生产回归。
- 2 项正常完成用例因测试夹具在 Windows 写出 CRLF 触发冻结清单哈希不一致：上传器/前置检查采用文本读取再编码，最后检查采用原始字节。Linux 正式生成的 LF 清单不触发该差异。它是跨平台兼容性注意项，不据此更改现有 Linux 业务逻辑。
- 后续独立 runner **只**将测试类 `_freeze` 写临时 JSON 的换行固定为 Linux LF；不修改包内代码、断言或最终报告字节，不关闭任何完成门禁。7 项 Shell 用例整体跳过，即使其中部分参数检查在 Windows 能通过，也不冒充完整 Linux 验收。
- runner 首轮进程未在启动时开启 UTF-8，子进程输出按 GBK 解码，导致 19 个本地测试框架 errors。已增加启动检查，并使用 `python -X utf8` 原样复跑，58/58 可执行项通过。该错误与 Hermes 业务逻辑无关。

运行命令（在 `apps/api` 下，输出证据必须为新的路径）：

```powershell
python -X utf8 -B scripts/review_mpsr_boundary_bundle.py 'C:\Users\Mayn\Desktop\AI开发\mpsr-boundary4-20260917T062911Z' --output '../../docs/verification/mpsr-boundary4-next-review.json'
python -X utf8 -B scripts/audit_mpsr_upload_binding.py 'C:\Users\Mayn\Desktop\AI开发\mpsr-boundary4-20260917T062911Z'
python -X utf8 -B -m unittest discover -s tests -p 'test_*.py'
```

## 字节与契约核对

| 类型 | 大小 | SHA-256 | 回环接收 |
| --- | ---: | --- | --- |
| xlsx | 93262 | a3738adbd1b347ca604e1d46e9b9ada90565ef52409b07e38fd91a9ade231cdd | 1 次 PUT，大小/哈希一致 |
| report_zip | 40755 | 258a08f7cc65886a63fc196fac75ba0f1d93c602298ab69352e3f568607daf12 | 1 次 PUT，大小/哈希一致 |

完成响应明确保留 `mode=offline_mock`、`production_upload_credential=false`；远端状态仍未验收。此处调用了真正的 Hermes 响应验证器和本地应用契约验证函数，但质量审计使用包内不可变 fixture，**没有从原始市场数据重跑完整 report-quality 数学/渲染校验**。

本地后端 `prepare_cos_transport` 的 product_selection 最终阶段，以及 `_build_product_selection_prompt`，已经是 `xlsx + report_zip`；MIME 分别为 XLSX 标准类型与 `application/zip`，对象名为 `report.xlsx`、`report.zip`。不需要为此把选品改回 md，也不需要修改运营的旧 xlsx+md 契约。Hermes 报告中“后端仍是 xlsx+md”不能代表当前本地代码，远端镜像须在 staging 实查。

该离线消费者检查只证明结构可解析，未运行真实 COS verify，不能把离线响应当作生产上传凭证；线上完成仍必须通过既有远端 size/SHA-256 校验。

## 下一步与发布边界

1. 用户授权后，仅在隔离 staging 检查实际源码/镜像、artifact 类型、Content-Type 和签名服务白名单。保留旧版本及回滚方式，不重启生产。
2. 在原生 Linux 对该同一代码态补跑全部 52+13 项测试及正式 shell finalize 门禁；已归档日志不能代替本次独立复跑。只报告 pyc，不擅自删除。
3. 新建唯一测试 job_id；不覆盖既有任务或 COS key，不调用付费 MCP，不重跑 mr-d108…。
4. 验证真实 presign → 两份最终字节 PUT → 上传记录 → finalize → 后端 verify → 下载。xlsx/ZIP 的 size、SHA-256 均须与冻结清单及响应一致，失败不得标 completed。
5. 负例验证无效 key、错误/缺 Token、过期签名/部分失败、远端字节不一致均阻断；不要打印 Token 或完整签名 URL。
6. staging 通过后再报告验收结果；生产发布须另行确认，只发布本任务已审核改动，不包含协作者分支。

目前无需给 Hermes 再开一轮统计逻辑或业务规则修改。Linux 入口、真实 COS 和最终部署状态尚未独立验收，均如实保留为待办。
