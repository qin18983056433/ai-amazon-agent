# Hermes 上传绑定源码审查与隔离复现

> 后续状态：本文保留旧包的原始失败证据。新版 boundary4 已于同日完成本地复核，11/11 探测通过；见 `mpsr-boundary4-review-20260917.md`。不要把本文旧包结论当作新包的当前状态。

审查日期：2026-09-17。

对象：`mpsr-uploadbind-20260917T054825Z` 下载包。该包不是可独立运行的完整 Skill。

## 结论

**暂不进入真实 staging 上传验收。** SHA256SUMS_all 中 30/30 文件哈希匹配，但新增控制流探测 11 项仅 2 个对照满足预期，9 个缺陷探测未满足预期，归为以下四组源码问题。这不等于 Hermes 原有 27 项测试失败，原测试没有覆盖这些组合。

当前项目完整后端 unittest 仍为 135 项通过。本轮没有修改 API 业务逻辑、线上、Hermes、环境变量、数据库或原下载包；没有 COS/MCP 请求、没有实际 HTTP PUT、没有启动或停止任何服务。仅增加本地复现脚本、报告和机器可读证据。

## 复现边界

`apps/api/scripts/audit_mpsr_upload_binding.py` 直接加载包内清单生成器、上传器与 finalizer，使用新建临时目录中的合成测试文件。

- 上传 helper 替换为内存调用记录器；所谓“PUT 次数”是调用 `upload_file` 的次数，不是实际网络请求。
- helper 的类型校验返回经典 xlsx+md 不兼容，进入包内实际 fallback 分支。
- 因包缺少 `task_dir.py` 等依赖，finalizer 导入的完整 `validate_response` 被隔离替身替换；本次两个 finalizer 异常均在该验证器调用之前发生，因此并未依赖其通过结果。
- 未运行包内 shell 入口：其包含默认 `find ... -delete`，也没有完整生成器依赖；未执行被拒绝的历史清理动作。
- 不能据此声称完整 Hermes 测试重跑、真实 helper HTTP 行为或远端 COS 验收通过。

## 源码发现

### A. 新任务副本仍错误使用目录名生成 key

`scripts/build_response_artifact_manifest.py:179` 在没有旧 artifacts 时用 `dir_id`，而不是已解析的 `resolved_id` 构造 key。

独立输入：临时目录名 `task`；response.request_id 为合法 `mr-` 加 32 位小写十六进制；response.artifacts 为空；显式传入同一 task_id；两份文件存在。

结果：生成 `market-research/task/reports/...`，随后自己的归属校验拒绝。新建任务/第一次完成及 `--cache` 副本不能依赖历史 completed response 中已有 key。原测试总是预填旧 artifacts，遮蔽该分支。

### B. 上传前目标集和任务归属检查不完整

`scripts/upload_frozen_artifacts.py:149` 使用 `setdefault`，只检查必需类型是否存在。

实测重复 xlsx、额外 md 均 exit 0，继续调用上传器两次。冻结清单与 targets 一起指向另一合法任务，或一起使用 `reports/other.xlsx` 时也上传两项并报告成功：该脚本只检查两处互相相等，没有在 PUT 前独立核对当前任务及完整白名单。

后端会在返回阶段拒绝错误 key，但那发生在上传动作之后，不能替代上传前校验。`check_key_ownership` 自身也只是未锚定的路径片段 search，未校验完整 key 后缀。

### C. 两份文件未全部预检，第二份异常时已上传第一份

`scripts/upload_frozen_artifacts.py:197-220` 将文件检查和 PUT 放在同一个循环。

只让第二份 ZIP 在冻结后变化或缺失：两例均调用一次 XLSX 上传，然后 exit 2，没有写上传记录。当前“nothing was uploaded”提示不符合实际，重试也可能重复发送第一份。

应在第一次 PUT 前完成两份文件的全量预检；传输开始后的失败属于另一类，需要保留真实部分上传记录，不要求删除/回滚已写的远端对象。

### D. 某些异常退出不撤销旧 completed

`scripts/finalize_response_completed.py:119-123` 解析质量 JSON 失败直接 return 1，没有调用 `_fail`；残留 completed 保持存在。

`scripts/finalize_response_completed.py:175-183` 没有拒绝合法 JSON 值 null；随后在 `record.get` 处抛 AttributeError，残留 completed 也存在。

对照：质量 JSON 合法且 validation_passed=false 时，原代码确实删除旧 completed 并退出失败；不是探测脚本误认为所有失败都会残留。

相关静态问题：shell 质量验证步骤只 grep 输出中的 true，没有将该命令退出码作为硬门禁；代码状态最后检查不一致只设置 STATUS=1，此时已写/已归档 completed。异常退出、验证失败与“本轮有效完成文件”的生命周期需要统一处理，不能只覆盖 happy path 和已列举的失败。

## 打包与文档问题

- 包内 `validate_response.py --help` 即出现 `ModuleNotFoundError: No module named 'task_dir'`。新增上传 helper 也不在包里。不是证明服务器缺依赖，但本地无法独立复跑原测试。请提供对应版本依赖和哈希，或提供同一代码态的完整离线可运行 Skill 副本。
- HANDOFF.md 调用链仍写后端目标 `[xlsx, md]`。本地后端对 product_selection 明确使用 `[xlsx, report_zip]`。更正文档，不要改回 md 或放宽运营 Skill。
- shell 默认进行 pyc 删除；此类清理不应作为无人值守业务完成的前置条件。本次没有执行。可保留禁止生成字节码设置，将历史清理留给单独获准的维护操作。

## 实测结果

| 探测 | 实际行为 | 是否符合预期 |
| --- | --- | --- |
| 正常上传对照 | exit 0，调用两次，写记录 | 是 |
| 重复 target | exit 0，调用两次 | 否 |
| 额外 md target | exit 0，调用两次 | 否 |
| 冻结与 target 同指向他人任务 | exit 0，调用两次 | 否 |
| 错误后缀 other.xlsx | exit 0，调用两次 | 否 |
| 第二份 ZIP 变化 | exit 2，已调用一次，无记录 | 否 |
| 第二份 ZIP 缺失 | exit 2，已调用一次，无记录 | 否 |
| 新 task 副本，无旧 artifacts | key 构造后自校验拒绝 | 否 |
| 质量 JSON 损坏 | exit 1，旧 completed 保留 | 否 |
| upload_record 为 null | AttributeError，旧 completed 保留 | 否 |
| validation_passed=false 对照 | exit 1，旧 completed 清除 | 是 |

机器证据：`verification/mpsr-uploadbind-local-probes-20260917.json`。

从 `apps/api` 重现：

```powershell
python -B scripts/audit_mpsr_upload_binding.py 'C:\Users\Mayn\Desktop\AI开发\mpsr-uploadbind-20260917T054825Z'
```

当前预期 exit 1；不得将它改为无条件 exit 0。该脚本是本次外部实现的控制流探测，不加入应用常规 unittest，也不修改原包。

下一步：将 `hermes-uploadbind-source-review-fix.md` 交给 Hermes，仅修正上述现有入口规则及遗漏测试。修复包源码核验通过后才进行另行授权的真实 staging 上传。
