# 前端与基准评测

开发阶段由 Codex 执行 Skill，前端通过 `review-skill-task-v1` 文件任务单交接：产品 ASIN、竞品 ASIN、分析模式及评论文件清单。Codex 返回 `中文分析结果.json` 和 `亚马逊评论洞察分析报告.xlsx`。后续 Hermes 应保持同一任务与结果契约，只替换执行通道。

前端不得宣称浏览器已直接调用 Codex。旧 Agent API 保留为独立模式，避免把数据库流程混入文件型 Skill。

运行 `scripts/benchmark.py` 生成中文 JSON/Markdown 基准报告。质量指标区分结构覆盖、同源证据通过率、非空提取率和人工语义准确率；缺少人工金标准时，语义准确率必须标记未评测。大规模 dry-run 只验证批次规划和聚合，不冒充真实模型 Benchmark。
