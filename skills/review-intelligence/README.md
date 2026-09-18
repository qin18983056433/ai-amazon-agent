# Amazon Review Intelligence Skill

一个文件化、可追溯的 Amazon 评论分析 Skill。它可以读取 XLSX/CSV 评论或由 Codex/Hermes 获取的 ASIN 数据，调用已配置模型完成评论级分析和全局母标签归并，并生成中文 JSON、Markdown 与业务工作簿。

## 架构边界

- Skill：清洗、时间筛选、去重、批处理、模型调用、母标签归并、统计、竞品对比和报告生成。
- 模型输出：`extract-v6` 精简 JSON；保留五维 VOC 主分类，并为每条证据增加固定 15 维业务编码；模型交互只使用批次短编号（如 `R001`），完整哈希仅保留在系统缓存层；从明确场景提取功能型人群角色/活动/所有权/使用目标，禁止推断人口属性；区分已发生的负面事实与尚未满足的期望；安全修复代码围栏/解释前后缀，对遗漏评论只补跑缺失记录。
- Codex/Hermes：读取任务、按授权调用卖家精灵/西柚 MCP，并把真实响应缓存为文件后交给 Skill。
- Web 后端：上传、任务状态、进度和下载接口；不实现分析规则。
- 前端：参数输入、简洁摘要和文件下载。

Skill 不启动常驻 HTTP 服务，也不依赖旧 Agent 项目或特定 Web 后端源码。

## 环境

- Python 3.11+
- Ollama 兼容 `/api/chat` 接口
- 生成 XLSX 时需要 Node.js 和 `@oai/artifact-tool`；Codex 工作区可通过 bundled workspace dependencies 提供。仅生成 JSON/Markdown 不需要 Node.js。

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python -m pip install pytest
```

复制 `config/development.example.json` 为 `config/development.json`，填写本地模型地址。后者已被 Git 忽略。

## 核心流程

1. `run_review_intelligence.py plan`：读取、筛选、去重并规划批次。
2. `run_review_intelligence.py execute-local`：并发执行评论级模型分析。
3. `run_review_intelligence.py summarize`：生成保留细标签的初始 JSON。
4. `consolidate_labels.py`：先按用户目标、功能任务和结果维度生成跨 ASIN 共用的紧凑母标签词表，再将细标签约束映射到既定母标签；随后执行母桶间语义重叠审查，把“同对象族 + 同核心任务、仅位置/原因/条件/结果不同”的桶继续合并，并校验压缩率、单标签桶率、母子同名率、完整性与降级状态。
5. 再次 `summarize --label-map`：生成最终统计 JSON。
6. `build_markdown.py` 和工作簿脚本：生成中文业务交付物。

完整参数和数据契约见 [SKILL.md](SKILL.md) 及 `references/`。

## 验证

```powershell
python -m pytest -q
python C:\path\to\skill-creator\scripts\quick_validate.py .
```

上传前确认 Git 变更中不包含 `.venv/`、`config/development.json`、任务数据、缓存、日志或任何 MCP 密钥。
