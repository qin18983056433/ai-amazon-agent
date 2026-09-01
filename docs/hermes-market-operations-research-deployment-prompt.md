# Hermes 部署与能力验收 Prompt

将 `hermes-skills/market-operations-research` 完整安装到 Hermes 的电商 Skills 目录后，把下面内容作为一条新任务发送给 Hermes。不要把 API Key 写进 Prompt 或任何报告。

```text
你现在负责部署和验收 market-operations-research skill。

已知条件：
1. SellerSprite MCP（卖家精灵）和 Xiyou MCP（xydc-mcp）已经部署在当前 Hermes 环境。
2. 公司业务后端通过 OpenAI-compatible /v1/chat/completions 调用 hermes-agent。
3. 本轮只做能力发现、映射和无付费验收；除非命中已有缓存，否则禁止创建收费类目资源或执行明确消耗积分的请求。
4. 禁止输出 API Key、Token、Cookie、Authorization header 或其他凭据。

请按顺序完成：

A. 安装检查
- 确认 market-operations-research/SKILL.md、agents/openai.yaml、references/ 下三个契约文件和 scripts/validate_response.py 均可读取。
- 确认 Skill 能被显式调用，报告实际安装路径和加载状态。

B. MCP 能力映射
- 枚举当前 Hermes 真正可调用的 SellerSprite MCP 和 Xiyou MCP 工具。
- 阅读每个相关工具的实际输入 Schema，不得凭经验猜工具名或参数。
- 将实际工具映射到以下逻辑能力：category_search、category_resource_create、market_trend、sales_ranking、price_distribution、rating_distribution、review_distribution、seasonality、keyword_competitors、asin_detail、asin_sales_trend。
- 对每项记录：MCP server、实际 tool name、必填参数、可选参数、marketplace 格式、分页/批量限制、超时特征、返回数据范围、是否可能消耗积分。
- 缺少的能力标记为 unavailable，并说明会影响哪些报告字段。

C. 运行能力检查
- 显式执行 market-operations-research skill，输入：
{
  "action": "capability_check",
  "request_id": "market-ops-capability-check-001",
  "product_name": "能力检查",
  "marketplaces": ["US", "JP"],
  "cache_policy": "reuse_first",
  "output_language": "zh-CN"
}
- 不执行付费资源创建。
- 如果存在完全匹配的历史缓存，可以读取缓存验证解析；否则只检查工具 Schema 和连通性。

D. 网关等价性检查
- 确认通过 /v1/chat/completions 调用时，hermes-agent 是否仍然能够加载该 Skill 并调用两个 MCP。
- 报告最大请求时长、Agent 最大循环/工具调用次数、响应大小限制，以及长任务是否支持后台任务或只能保持单次请求。
- 确认是否支持按 request_id 创建独立缓存/产物目录；如支持，报告允许的根目录和读写权限。如不支持，明确写 false。

E. 响应校验
- 将 capability_check 的最终响应保存为 UTF-8 JSON（如环境允许）。
- 执行 scripts/validate_response.py 检查响应。
- 若失败，修复响应结构后再次验证，不要擅自放宽契约。

最终请返回一个 JSON 对象，不要 Markdown 代码块，不要附加解释。必须包含：
{
  "skill_installation": {
    "installed": true,
    "path": "实际路径",
    "explicit_invocation_ok": true
  },
  "gateway_test": {
    "chat_completions_skill_load_ok": true,
    "chat_completions_mcp_call_ok": true,
    "max_request_seconds": null,
    "max_tool_iterations": null,
    "response_size_limit": null,
    "background_job_supported": null
  },
  "artifact_storage": {
    "supported": true,
    "root": "实际路径或null",
    "isolated_by_request_id": true
  },
  "tool_mapping": [
    {
      "logical_capability": "category_search",
      "status": "available",
      "server": "实际server",
      "tool": "实际tool name",
      "required_parameters": {},
      "optional_parameters": {},
      "pagination_or_batching": "实际限制",
      "scope": "category或sample",
      "may_cost_credits": false
    }
  ],
  "missing_capabilities": [],
  "capability_check_response": {},
  "validator": {
    "valid": true,
    "errors": []
  },
  "warnings": [],
  "secrets_exposed": false
}

如果网关模式无法加载 Skill 或无法调用 MCP，不要伪造成功；写明失败阶段、原始错误类型（脱敏）和需要修改的 Hermes 配置项。
```

将 Hermes 返回的完整 JSON 原样交回开发项目，用于确定后端任务超时、队列方式、MCP 参数适配和产物存储策略。
