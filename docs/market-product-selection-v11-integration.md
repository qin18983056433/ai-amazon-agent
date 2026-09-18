# 市场调研-选品：Hermes 1.1 本地后端适配验收

> 最新状态（2026-09-17）：boundary4 已完成授权范围内的 Linux staging / 真实 COS 验收，详见 `mpsr-staging-acceptance-20260917.md`；生产未发布。本文下述旧冻结包大小/哈希不一致作为历史证据保留，不表示最新补包仍有同样问题。

日期：2026-09-17。代码分支：`integration/local-20260907`。

## 结论

本地后端适配已完成，完整 unittest 套件 **135 项通过**。下载包的真实响应能通过新的质量字段门禁；但交付包 **尚未通过响应与最终文件的字节一致性验收**，不能据此上线或宣称真实 COS 联调完成。

未部署、未启动服务、未修改数据库/环境变量/密钥、未调用 Hermes/MCP/COS、未重跑或覆盖任何生产任务，未合并协作者分支。

## 修改范围

- `apps/api/app/services/market_research_service.py`：最终选品质量契约由 1.0 改为 1.1；发送冻结版审计要求及最终上传顺序；保留原始响应后校验，失败不能标为完成；最终文件严格限定两个有效清单项。
- `apps/api/app/services/market_product_selection_quality.py`：新增 1.1 审计门禁。只作用于新收到的 `generate_segment_report` 完成响应。
- `apps/api/tests/test_market_research_contract.py`：原有回归使用真实 1.1 审计样本。
- `apps/api/tests/test_market_product_selection_quality.py`：新增 22 项测试（其中字段变异测试还包含多组 subTest）。
- `apps/api/tests/fixtures/mpsr_v11_response.json`：下载响应的契约投影；保留实际审计数字和原始过期清单，删去不用于测试的字段及服务器源路径。不是重新上传后的响应。
- `apps/api/scripts/verify_mpsr_release_bundle.py`：只读、离线交付包检查，不修补原件，不执行包内指令，不请求网络。

## 门禁与兼容边界

1. 三个审计对象 `outlier_audit`、`metric_quality_audit`、`conclusion_registry_audit` 的 summary 与 report_quality_audit 副本必须一致；拒绝布尔值冒充计数、缺字段、负数、NaN/Infinity。
2. 保留排序、零样本、同口径金额/增长率等原门禁；新增期间、商品数量、跨格式/源值、来源链、差额误标、极端增幅安全披露等错误计数门禁。
3. 结论注册表 10 个错误计数必须为整数 0；注册数、展示唯一数及展示次数为正，数量与保留/改写/抑制闭合。
4. 价格统计必须使用审核保留商品范围。典型价格排除集合须等于检出离群 ASIN 与不可用候选 ASIN 的并集，且样本池数量闭合。
5. 不要求 `unverified_count == 0`。本样本 7 条未验证指标已隐藏，允许完成；阻断级/展示/结论引用未验证值仍拒绝。来源审计 `low_base_count=2` 与指标行审计 `low_base_metric_count=5` 属于不同统计域，不能强行改成相同数。
6. 旧 `conclusion_eligibility_audit` 的零引用计数不能替代新的强制 registry 审计。`schema_version=3.0` 是工作流响应版本，与质量契约 `1.1` 不冲突。
7. `summary.segment_order` 是编号工作表名；质量对象中的顺序是展示名称，不按字符串直接等同比较。校验唯一性、数量及 canonical/rendered 对齐；没有硬编码钢筋钉的细分名称。
8. 下载样本中的 `summary.segment_inventory={}` 不用来证明细分正确性；当前以冻结契约中的数量及 mismatch 审计门禁验收。后端不重算底层市场数据，不声称独立复核了所有表格与结论。Hermes 的实际产物验证仍必需。
9. 已完成历史任务不重新校验，不迁移/改写数据库，不改变既有下载契约。运营模块、清洗、两个人工审核门不受新增质量门禁影响。
10. 原有 COS 对象路径、size/SHA-256 校验保留。COS 验证失败仍为失败任务；本次没有添加自动重试/重新排队。

## 实测

在 `apps/api` 目录执行：

```powershell
python -B -m unittest discover -s tests -p 'test_*.py'
```

结果：`Ran 135 tests ... OK`，exit 0。包含原有 113 项及新增 22 项；`git diff --check` 通过（Git 仅提示 Windows 换行转换）。Worker 回放隔离数据库与外部网络，使用真实 COS 验证函数、mock 最底层 HTTP 调用：

- 合法 1.1 响应 → COS verify → 完成。
- 非法质量审计 → 保留响应与已有阶段信息 → 失败，不发 COS 校验、不重复发 Hermes 请求。
- COS 字节校验失败 → 失败，不自动重发请求。
- 历史 1.0 任务 → 可读取结果并解析已有下载清单，不调用新门禁。

只读交付检查：

```powershell
python -B scripts/verify_mpsr_release_bundle.py 'C:\Users\Mayn\Desktop\AI开发\mpsr-batchC2-final-20260917T032651Z'
```

结果：`contract_valid=true`；两个哈希清单中 **18/18 文件匹配**；`valid=false`、exit 1（预期阻断，并非隐去失败）。详见 `verification/mpsr-v11-bundle-check-20260917.json`。

| 文件 | 响应声明大小 | 实际大小 | 响应声明 SHA-256 | 实际 SHA-256 |
| --- | ---: | ---: | --- | --- |
| XLSX | 89948 | 93262 | `07426809b20c840523dc7734c0563b94165bebe4a06c2f22dbd1c605a9b92844` | `a3738adbd1b347ca604e1d46e9b9ada90565ef52409b07e38fd91a9ade231cdd` |
| Markdown ZIP | 36434 | 40755 | `de896d690bf496a192692560de0c2c2295da5984ab7e1493def138e5f16872e3` | `258a08f7cc65886a63fc196fac75ba0f1d93c602298ab69352e3f568607daf12` |

另：文字报告宣称质量 JSON 哈希为 `fca48440…`，包内实际及 SHA256SUMS_auditfiles 均为 `6892047ee06a7e61aaa6b9c1bdbdfc4be70b074479c4cdcf597fbf93ee1ae6b0`。包内 JSON 与响应中的质量对象一致；应修正文档记录，不为匹配文字哈希篡改文件。

## 发布前仍缺什么

1. Hermes 提供一致的最终文件、响应、哈希清单及 §8.5 冻结契约文档。补包说明见 `hermes-mpsr-v11-handoff-followup.md`。
2. 新测试任务在 staging 完成真实上传 → verify → 下载 SHA-256/size 核对，且确认消费者下载的是该轮验证过的最终产物。测试必须使用新的 job_id，不覆盖历史生产对象。
3. 经授权再部署生产；本地测试不能代替上述网络验收。现有 COS verify 只能证明响应清单与 COS 对象一致，不能凭空证明“旧对象+旧清单”就是这一轮的最新分析报告。

本次无需前端改动、无需数据库迁移。发布/回滚应使用后续审核的代码版本，不对当前脏工作树执行 reset，不复用旧版 1.0 Hermes 修复 prompt。
