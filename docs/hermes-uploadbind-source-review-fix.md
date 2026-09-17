# Hermes：按源码实测修复上传绑定遗漏分支

```text
Codex 已检查 mpsr-uploadbind-20260917T054825Z 实际源码，30/30 包内哈希一致。
另写了不联网、不调用真实 helper、不动原件的隔离探测：11 项中两个对照正常，
9 个边界探测未通过。它们是原 27 项矩阵没有覆盖的组合，不是否认原测试日志。
请只修以下四组现有规则的实现，不扩大到统计算法、报告内容、网关或后端。

A. 首次完成/任务副本 key 构造
build_response_artifact_manifest.py:179 用 dir_id 构造新 key。
task 目录名为 task、response.request_id 为合法 mr-加32位小写十六进制、
artifacts=[]、显式 task-id 也正确时，仍生成 market-research/task/... 后自拒绝。
改为按已验证且与当前 request_id 一致的任务 ID 构造，不依赖旧报告清单。
补“全新任务、没有旧 artifacts、--cache 副本、显式正确 ID”测试。

B. 第一次 PUT 前严格校验目标集合和归属
upload_frozen_artifacts.py:149 setdefault 静默吞重复，只检查 missing_types。
重复 xlsx、额外 md、冻结和 targets 同时指向别的任务、other.xlsx 均实测继续上传。
强制目标与冻结清单都是恰好两个对象，type 分别为 xlsx/report_zip，各一次；
完整 key 必须精确为当前任务的 reports/report.xlsx 或 reports/report.zip。
当前任务 ID 用 mr-[0-9a-f]{32} 校验，不能仅 regex.search 某个路径片段。
在上传前核对 request_id/task_id/类型/完整 key/PUT/生产 HTTPS 与后端下发 headers。
不能把两份错误输入互相相等当作任务归属正确；不要改通用 market-analysis 的旧契约。
以上非法情况统一 0 次 PUT，并提供负例证据。

C. 两份文件全量预检，再开始上传
当前循环逐个检查然后 PUT；ZIP 变化/缺失时 XLSX 已上传，但没有 upload_record，
并错误提示 nothing was uploaded。将两份文件检查完成后再进入上传循环。
补“第二份 ZIP 变化/缺失”测试，都应 0 次 PUT。
传输开始后发生的异常必须保留已完成/失败/未尝试的真实记录并阻断完成，
不能用预检通过保证之后永不变化，也不要求删除已上传远端对象。

D. 所有失败分支不留下本轮可误用的 completed
finalize_response_completed.py:119-123 质量 JSON 无法解析直接 return，未调用 _fail；
upload_record 为 JSON null 未被拒绝，随后 AttributeError。两例均留下陈旧 completed。
统一处理 JSON 类型/解析、缺文件、缺参、验证器失败、异常退出等失败生命周期。
仅操作经边界校验的本任务完成文件，可隔离/失效标记；不得广泛删除目录。
最终响应原子写入，只有全部门禁成功才可发布与归档为本轮 completed。
shell 中捕获实际验证器退出码且要求 validation_passed is True；不能仅 grep true。
任何后置门禁（包括代码状态一致性）失败也不能留下可被读取的“本轮完成”文件。
补审计坏 JSON、record=null/[]/字符串、缺文件、非零退出但 stdout=true 等测试。

交付要求：
1. 不只测函数，原正式入口回归与新负例都通过，保留原有保护，不清零真实审计计数。
2. 当前包缺 task_dir.py，validate_response.py --help 就无法导入；helper 也不在包中。
   提供同代码态的可离线运行依赖及 SHA256，测试 fixture 不依赖生产路径。
   不需要打包凭据、配置、Token；也不要伪装执行了未实际运行的完整验证器。
3. HANDOFF 调用链目标应是 xlsx+report_zip，改正旧 xlsx+md 文案。
4. 不在默认无人值守链路自动执行 find -delete 清理；保留 PYTHONDONTWRITEBYTECODE，
   已被拒绝的清理不要换命令重试，维护清理留给另行授权。
5. 修改前备份实际文件，原冻结产物、生产任务不动；只在临时副本进行离线测试。
6. 不请求 MCP/COS，不改 ai-amazon-agent/统计/密钥，不放宽审批，保留当前两段式设计。
7. 返回按这四组对应的修改文件、测试命令、真实结果、完整依赖清单和新包路径。
```
