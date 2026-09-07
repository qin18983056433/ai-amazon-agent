# Hermes 市场调研-运营 V2 部署 Prompt

> 在 Hermes 服务器的管理员维护会话中执行，不要在面向运营人员的普通市场调研聊天窗口中执行。

请部署并验证 `market-operations-research` V2。不得修改其他 Skill、Hermes 系统提示词、长期记忆、MCP 密钥或现有业务数据。

## 已上传文件

我会把完整目录上传到：

```text
/home/leping/uploads/market-operations-research-v2/
```

目录必须包含：

```text
SKILL.md
agents/openai.yaml
references/input-output-contract.md
references/cleaning-review-workflow.md
references/data-summary-contract.md
references/mcp-workflow.md
references/analysis-methodology.md
references/company-brands.md
scripts/validate_response.py
scripts/cos_transfer_contract_test.py
assets/golden/运营数据汇总模板.xlsx
assets/golden/运营报告参考样例.md
assets/golden/template-manifest.json
```

## 部署要求

1. 检查上传目录完整，不接受缺失文件。
2. 根据 `assets/golden/template-manifest.json` 校验两个黄金资产的 SHA-256；不一致立即停止并报告，不得自行重建模板。
3. 备份现有目录：

```text
/home/leping/.hermes/skills/ecommerce/market-operations-research
```

备份目录名带 UTC 时间戳。不要删除旧备份。
4. 将上传目录原子替换为正式 Skill 目录，并保持 Hermes 运行用户可读、任务产物目录可写。Skill 文件不得包含 API Key、Cookie、签名 URL 或 MCP Header。
5. 重新加载 Hermes Skill 索引；只在当前 Hermes 版本确实要求时重启服务。
6. 执行 `capability_check`，发现并记录当前环境中 SellerSprite、Keepa、Amazon详情页、文件处理、COS 与视觉辅助模型的精确工具名和参数 Schema。禁止猜测工具名，禁止在能力检查中创建付费类目资源。

## 必须验证的行为

### 上传文件阶段

- 上传文件但未提供 `cleaning_keywords` 时必须拒绝。
- 有上传文件时只能先执行 `action: clean`。
- 清洗规则：ASIN去重、空品牌归为Unknown、非法值剔除并审计、极端价格/销量只标记 `outlier_flag`、按标题关键词删除不相关行。
- 必须保留原始B列图片及嵌入图片。
- 清洗完成只输出 `cleaned_xlsx`，状态为 `awaiting_review`，随后停止；不得提前调用销量、Keepa、详情页或视觉工具。
- 回复必须包含：

```text
人工审核标准：根据图片列的内容判断是否是同类产品，相同类做保留，不相关就删除。
请审核当前已清洗完成的表格，审核通过没有修改请回复：继续执行。如果需要修改请直接上传修改后的文件回复：已修改，继续执行
```

### 人工审核后阶段

- 只有 `action: research_after_review` 且 `review_approved: true` 才能继续。
- 用户上传修改后的文件时，以修改文件为准；没有上传时复用同一 `request_id` 的清洗结果。
- 只使用真实来源值。未返回不得按0、估算、插值或推测。
- 月销量缺口按精确ASIN和月份查询 SellerSprite；季度价格缺口使用 Keepa 实际历史记录计算。
- 颜色、形状、尺寸、直径、数量依次使用原始文本、Amazon结构化参数、五点、精确ASIN详情和图片。
- 主模型 DeepSeek 不得声称看见图片。图片路径或URL必须交给已配置的 `custom:ephone / gpt-5.4-nano`，例如：

```text
看一下 /home/leping/task/image.png，只转录图片中明确可见的规格文字，不要猜测。
```

- 只有图片明确证明的值必须标记 `AI图片识别，待复核`；图片外观推断但无明确文字时保持未解决。

### 最终文件

- 必须复制黄金 Excel 模板后清空示例数据，再回填当前任务数据；不得重新设计样式。
- Sheet 顺序必须是：`数据汇总`、`品牌`、`市场需求`、`销售量`、`平均单价`。
- `市场需求` 的前7列必须是：`ASIN`、`品牌`、`颜色`、`形状`、`尺寸（ft）`、`直径`、`数量（pcs）`，之后才是月度销售额。
- 缺失状态仅允许：`未上架`、`数据源无记录`、`待人工审核`、`AI图片识别，待复核`。
- 最终仅向业务端返回 `数据汇总.xlsx` 和 `市场调研-运营分析报告.md`，通过分配的私有COS PUT目标上传。

### 报告规则

- 公司品牌：MYSIT、AAGUT、OK5STAR、EUOKOK、VVOKGO。
- 钢筋钉报告中 MYSIT 不纳入公司份额，因为 MYSIT 只有草坪钉、没有钢筋钉。
- 报告最前面依次展示：公司品牌总体份额；大细分市场（优先长度×形状）；公司在每个细分内的份额；运营或新品验证建议。
- 公司已有SKU但份额低：先建议库存、价格、Review/评分、主图详情转化、优惠和变体承接的运营诊断，不得自动建议上新。
- 大细分市场没有公司SKU：只能建议进入新品验证池，先验证供应链、成本、目标价、专利和可制造性。
- 细分规格含 `AI图片识别，待复核` 时，必须醒目标注并暂停新品结论。

## 验收输出

部署完成后只返回一份部署报告，包含：

1. 正式 Skill 路径与备份路径。
2. 黄金资产 SHA-256 校验结果。
3. capability_check 的工具映射（不含凭据）。
4. 清洗硬暂停测试结果。
5. `research_after_review` 门禁测试结果。
6. Excel 五个Sheet、市场需求前7列表头、公式错误与渲染检查结果。
7. 报告公司品牌/细分市场/建议章节检查结果。
8. COS产物清单校验结果。
9. 任何未通过项；只要存在未通过项，不得声明部署成功。
