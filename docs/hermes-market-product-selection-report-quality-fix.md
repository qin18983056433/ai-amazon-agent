# Hermes 市场调研-选品报告质量修复 Prompt

将以下整段发送给 Hermes。

```text
只修改 `market-product-selection-research` Skill；不要修改运营调研 Skill、网关、密钥、COS 配置或 ai-amazon-agent。
请修复 market-product-selection-research 的最终 XLSX/Markdown 报告生成和质量验收。先备份，先离线测试，不调用付费 MCP，不覆盖现有生产产物，不重跑生产任务。

已确认回归任务：mr-d108ab8399614e0986ef6a423c886132。
已确认问题文件来自该任务的最终 XLSX 和 report.zip 中的 00_总体市场报告.md。只把现有任务目录中的缓存与产物作为只读回归样本；测试输出写入新的临时目录。

一、修复范围

只允许修改：
- /home/leping/.hermes/skills/amazon/market-product-selection-research/ 下与最终报告生成、契约、验证和测试相关的文件。
- 如任务目录内存在临时复制的报告生成脚本，只能把它用于定位；正式修复必须落到 Skill 的可版本化脚本/模板中，避免只修 mr-d108... 单个任务。

禁止修改：
- market-operations-research
- Hermes gateway、approval 配置和 MCP
- COS Bucket、Token、密钥
- ai-amazon-agent 前后端
- 已归档生产文件
- 数据清洗、人工审核和 accepted_asins 规则

二、标准细分顺序

报告中的所有细分总览表、细分详细指标表、Markdown 总表以及逐细分章节，必须严格按用户确认的规则声明顺序输出，禁止按销售额、销量、SKU 数或增长率二次排序。

本回归任务的标准顺序为：
1. J型 12寸以内
2. J型 12寸-18寸
3. J型 18寸以上
4. U型 10寸以内
5. U型 10寸-16寸
6. U型 16寸以上
7. I型 12寸以内
8. I型 12寸-18寸
9. I型 18寸以上
10. T型 14寸以内
11. T型 14寸-17寸
12. T型 17寸以上
13. 未匹配规则组（单独披露）

所有 13 行都必须出现，包括零样本细分；零样本使用 0 或“—”，不得省略，也不得改变顺序。一般化实现应读取当前任务的细分规则声明顺序，不要把钢筋钉规则硬编码成所有产品的通用规则。

已定位旧任务临时脚本中的错误模式：
ORDER_BY_R = [k for _, k in REBAR if SEGS[k]["n"] > 0]
ORDER_BY_R.sort(key=lambda k: -SEGS[k]["R"])
必须删除最终报告使用销售额排序的路径，统一使用 canonical_segment_order。

三、统一增长率口径

任何一行只要同时展示“本期金额、对比期金额、增长率”，三者必须来自同一批样本、同一时间范围、同一币种和同一聚合口径。

禁止继续出现：
- 金额列使用全市场金额，增长率却使用同 ASIN 可比口径。
- 季度表只展示全市场增长，却把“可比 ASIN 数”放在旁边，让用户误以为该增长率是可比口径。

季度、滚动 6 个月和 2026/1-8 同比统一采用以下展示：
- 全市场：本期金额、对比期金额、全市场同比。
- 可比 ASIN：可比本期金额、可比对比期金额、可比同比、可比 ASIN 数。
- 两套口径必须使用清晰、独立的列名。不能把两套数据拼成“+64.0% / +54.6%”而不解释顺序。
- 只有一套口径可用时，另一套显示“—”并写明原因。
- 2026Q3 必须明确标注“仅 7-8 月”，不能与完整季度直接比较而不提示。

每个展示百分比由报告生成脚本从同一行的本期值与对比期值重新计算并校验，允许因显示四舍五入产生不超过 0.1 个百分点的差异；超过即拒绝生成最终文件。

针对回归样本必须验证但不要硬编码数值：
- U型 10寸-16寸 2026Q1 全市场约 +200.0%/+203.0%，同 ASIN 可比约 -10.4%/-0.04%，n=11。报告必须把它识别为“扩容/样本结构变化”，不能把全市场增长写成存量商品普遍增长。
- U型 10寸-16寸 2026Q2 全市场约 +135.8%/+115.0%，同 ASIN可比约 +69.7%/+59.5%，n=17。
- U型 10寸以内 2026Q1 全市场约 +570.2%/+643.5%，同 ASIN 可比约 +403.9%/+479.3%，n=2，必须标记低覆盖和低基数风险，禁止进入排名或核心结论。
- 滚动 6 个月 U型 10寸-16寸全市场金额 $390,373/$238,030 对应约 +64.0%，若展示 +54.6%，金额必须换成同 ASIN 可比金额；不得混用。
- 2026/1-8 U型 10寸-16寸全市场金额 $445,036/$207,165 对应约 +114.8%，若展示 +89.6%，金额必须换成同 ASIN 可比金额；不得混用。

四、低基数、低覆盖与离群值

固定业务门槛：
- 对比期销售额 < 5,000 USD：标记“低基数，仅供参考”；可以在明细中保留金额和百分比，但不得进入增速排名、摘要、推荐或结论。
- 可比 ASIN 数 < 10：标记“样本不足”；可以在明细中保留，但不得进入排名或核心结论。
- 同时命中时两个标签都要显示。

品牌增长表同样应用低基数门槛。类似 $304→$64,653、$84→$1,739、$1,511→$54,769 的超高百分比不能作为高增长品牌结论。

价格/销售额离群值不得自动删除。对每个离群 ASIN：
- 标记疑似规格、包装数量或单位差异。
- 能从标题/规格可靠解析包装数时输出每件单价；不能可靠解析时保持原价并标记“单位口径待确认”。
- 禁止臆造包装数量。
- 最终质量检查使用稳健阈值（本回归样本可用 Q3 + 3*IQR）并记录方法、阈值、离群数和处理状态。

五、正确处理 unverified

已确认 outlier_verification.json 有 7 个 verdict=unverified 的价格指标，但旧 response.json 错误返回 unverified_count=0。这是严重契约错误。

修复后：
- unverified_count 必须反映真实数量，不得为了通过后端校验改写为 0，也不得把 unverified 偷换成 low_coverage。
- 非阻断 unverified 可以让任务完成，但 Markdown/XLSX 中不得显示该指标的具体数值；显示“—（证据不足，暂不展示）”。
- 未验证指标不得用于排名、摘要、结论、准入建议或评分。
- 高影响且无法安全隐藏的未验证/冲突指标必须停在 needs_input/outlier_review，不生成最终文件。
- low_coverage、low_base、unverified、conflict 四种状态必须分别计数。

六、Markdown 与 XLSX 输出

- Markdown 表必须是规范表格：表头、分隔行和每条数据各占一行，列数一致，不允许所有内容粘连成一行。
- XLSX 的“细分总览”和“细分详细指标”使用同一个 canonical_segment_order，并包含零样本行。
- Markdown 与 XLSX 的相同指标必须一致。
- 保留真实数值类型，百分比和金额不要写成难以复核的拼接文本。
- 允许逐行显示四舍五入导致合计与总额相差 1 USD，但必须在审计中记为 explained rounding；其他无法解释的对账差异必须阻断输出。
- 扫描 NaN、Infinity、Excel 错误值、非法 Markdown 表和异常公式；任一未解决问题都不得返回 completed。

七、新增最终报告质量审计

升级 Skill 的响应契约。generate_segment_report 返回 completed 时，summary.outlier_audit 必须包含非负整数：
{
  "total_checked_count": 108,
  "verified_count": 101,
  "unverified_count": 7,
  "conflict_count": 0,
  "low_coverage_count": 61,
  "low_base_count": 0,
  "blocking_unverified_count": 0,
  "displayed_unverified_count": 0,
  "used_in_conclusions_unverified_count": 0
}
上面的数字只是说明字段含义；测试时必须按真实数据计算。必须满足 total_checked_count = verified_count + unverified_count + conflict_count。

同时必须返回：
{
  "report_quality_audit": {
    "contract_version": "1.0",
    "canonical_segment_order": ["按规则声明顺序的全部细分"],
    "rendered_segment_order": ["最终 XLSX/Markdown 实际顺序"],
    "zero_sample_segments_included": true,
    "amount_growth_basis_consistent": true,
    "quarter_growth_basis_explicit": true,
    "workbook_markdown_consistent": true,
    "low_base_rules_applied": true,
    "price_outlier_rules_applied": true,
    "low_base_threshold_usd": 5000,
    "minimum_comparable_asins": 10,
    "segment_order_mismatch_count": 0,
    "row_math_mismatch_count": 0,
    "markdown_invalid_table_count": 0,
    "xlsx_formula_error_count": 0,
    "unexplained_reconciliation_count": 0,
    "unverified_metrics_displayed_count": 0,
    "unverified_metrics_used_in_conclusions_count": 0,
    "low_base_metrics_used_in_rankings_count": 0,
    "low_coverage_metrics_used_in_rankings_count": 0,
    "price_outliers_unhandled_count": 0,
    "validation_passed": true
  }
}

字段必须由验证脚本根据最终 XLSX、Markdown 和中间审计数据计算，不能由智能体凭文字判断后直接填 true/0。验证脚本失败时不得返回 completed 或上传最终产物。

八、测试要求

新增/更新自动化测试并运行完整离线回归：
1. 13 个细分在 XLSX 与 Markdown 中顺序完全一致，包含 4 个零样本细分。
2. 删除或打乱任意细分行时验证失败。
3. 滚动、同比、季度的每个显示行重新计算增长率，口径错配时验证失败。
4. 全市场与可比 ASIN 两套列名、金额、增长率和 n 清晰分离。
5. 对比期 <5000 USD 的指标不进入排名/结论。
6. 可比 ASIN <10 的指标不进入排名/结论。
7. 7 个真实 unverified 价格指标不得被计为 0，不显示具体数值，不进入结论。
8. 未验证数值出现在 Markdown 或 XLSX 时验证失败。
9. 品牌低基数超高增长进入排名时验证失败。
10. 价格离群 ASIN 被自动删除、未标注或可解析包装数却未给每件单价时验证失败。
11. Markdown 表格列数错误或粘连成一行时验证失败。
12. XLSX/Markdown 同指标不一致时验证失败。
13. 允许有明确解释的逐行四舍五入 1 USD 差异；其他差异失败。
14. response.json 审计计数与 outlier_verification.json 不一致时失败。
15. 非法响应缺任一 report_quality_audit 字段时 validate_response.py 拒绝。
16. 旧阶段 collect_raw、clean_after_raw、build_data_summary、accept_data_review 的契约回归全部通过。

必须用 mr-d108ab8399614e0986ef6a423c886132 的现有缓存做一次只读离线回归，生成新的临时 XLSX、Markdown 和 response.json，验证后比较：
- 原始缓存文件 SHA-256 不变。
- 原生产产物 SHA-256 不变。
- 不调用 MCP，不请求 COS，不上传，不覆盖原任务。

九、部署与汇报

完成后执行 /reload-skills；若当前会话无法执行，明确说明并给出需要人工执行的命令，不能把 skills_list 当成 reload 的完全等价替代。

最终返回：
1. 根因。
2. Skill 实际路径与版本。
3. 备份路径。
4. 修改文件清单。
5. canonical_segment_order 的来源与最终顺序。
6. 增长口径修复方式。
7. 低基数、低覆盖、unverified、价格离群处理方式。
8. 完整测试命令与通过数量。
9. 回归样本中新旧关键数据对照。
10. 新生成临时 XLSX/Markdown/response.json 路径及 SHA-256。
11. 原缓存与原生产产物未变化的 SHA-256 证据。
12. 是否调用 MCP：必须为否。
13. 是否修改 market-operations-research：必须为否。
14. 是否修改密钥/COS/gateway：必须为否。
15. /reload-skills 是否真实执行。
16. 未通过项与回滚命令。

在所有离线测试通过前，不要重跑生产任务 mr-d108ab8399614e0986ef6a423c886132，也不要把临时回归产物上传到 COS。
```
