# Hermes 市场调研 COS 传输升级 Prompt

将以下内容完整发送给 Hermes：

```text
你现在需要升级 Hermes 上的两个 Amazon 市场调研 Skill，使输入文件和最终报告通过腾讯云 COS 私有存储传输。

涉及 Skill：
- /home/leping/.hermes/skills/amazon/market-operations-research/
- /home/leping/.hermes/skills/amazon/market-analysis/
  - 如果 market-analysis 尚未安装，明确返回“未安装”，不要用 market-operations-research 代替，也不要擅自创建或修改其他 Skill。

目标：
1. 后端不再依赖 Hermes 与 ai-amazon-agent 之间的共享目录。
2. 输入文件由 ai-amazon-agent 上传到私有 COS，Hermes 使用短期签名 GET URL 下载。
3. Hermes 生成中文 .xlsx 和 .md 原始报告后，使用后端提供的短期签名 PUT URL 上传到 COS。
4. Hermes 最终只返回结构化任务结果和 COS artifact manifest；不要返回本机路径、永久公网 URL、COS SecretId/SecretKey 或其他密钥。
5. 两个版块严格调用不同 Skill：
   - 市场调研-运营：market-operations-research
   - 市场调研-选品：market-analysis
   禁止自动互相降级或替代。

请保持原有调研与报告内容规则不变，并新增/更新一份精简的 COS 传输契约 reference。不要把大段协议重复塞进 SKILL.md。

一、输入文件契约

{
  "input_files": [
    {
      "file_id": "uuid",
      "role": "market_dataset|keyword_dataset|competitor_dataset|product_definition",
      "original_name": "文件名.xlsx",
      "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "size_bytes": 12345,
      "sha256": "64位小写十六进制",
      "download_url": "短期签名 HTTPS GET URL",
      "expires_at": "ISO-8601 UTC 时间"
    }
  ]
}

执行规则：
- 只接受后端传入的 download_url；不得自行拼接 COS URL。
- 下载必须设置连接和读取超时，最多重试 3 次；仅对超时、连接断开、429、5xx 重试，并使用指数退避。
- 下载后必须校验 size_bytes 和 sha256；不一致立即失败，不得继续分析。
- 只允许 .xlsx 和 .csv；继续执行既有的文件安全与内容校验。
- URL 过期、403 或签名无效时返回 code=INPUT_URL_EXPIRED、retryable=true。
- 不得在日志、报告或最终 JSON 中完整打印带签名的 URL。

二、报告上传目标契约

{
  "artifact_upload_targets": [
    {
      "type": "xlsx",
      "filename": "产品名_运营市场调研.xlsx",
      "object_key": "market-research/{job_id}/reports/report.xlsx",
      "method": "PUT",
      "upload_url": "短期签名 HTTPS PUT URL",
      "headers": {"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
      "expires_at": "ISO-8601 UTC 时间"
    },
    {
      "type": "md",
      "filename": "产品名_运营市场调研.md",
      "object_key": "market-research/{job_id}/reports/report.md",
      "method": "PUT",
      "upload_url": "短期签名 HTTPS PUT URL",
      "headers": {"Content-Type": "text/markdown; charset=utf-8"},
      "expires_at": "ISO-8601 UTC 时间"
    }
  ]
}

执行规则：
- 必须生成真正的中文 .xlsx 和中文 .md 报告，不得把 JSON 文本伪装成报告。
- 必须严格使用目标中提供的 method、upload_url 和 headers 上传；不得自行获得或保存 COS 密钥。
- 上传前计算 size_bytes 和 sha256。
- PUT 成功仅限 HTTP 200/201/204；记录响应 ETag（若存在），但不要记录签名 URL。
- 上传最多重试 3 次；只重试超时、连接断开、429、5xx。
- 403/签名过期返回 code=ARTIFACT_UPLOAD_URL_EXPIRED、retryable=true。
- 任一必需报告上传失败，任务不得标记 completed；必须明确失败的 artifact type。
- 不允许返回 local_path 作为后端下载依据。

三、最终产物契约

artifacts 必须恰好包含 xlsx 和 md 各一份：

{
  "artifacts": [
    {
      "type": "xlsx",
      "filename": "产品名_运营市场调研.xlsx",
      "storage": "cos",
      "object_key": "market-research/{job_id}/reports/report.xlsx",
      "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "size_bytes": 82325,
      "sha256": "64位小写十六进制",
      "etag": "COS返回的ETag或null"
    },
    {
      "type": "md",
      "filename": "产品名_运营市场调研.md",
      "storage": "cos",
      "object_key": "market-research/{job_id}/reports/report.md",
      "content_type": "text/markdown; charset=utf-8",
      "size_bytes": 17774,
      "sha256": "64位小写十六进制",
      "etag": "COS返回的ETag或null"
    }
  ]
}

强制约束：
- storage 必须是 cos。
- object_key 必须与对应 artifact_upload_targets 完全一致。
- size_bytes、sha256 必须基于实际上传字节计算。
- 不返回 download_url、upload_url、local_path、stored_path、source_path、COS bucket、region、SecretId、SecretKey。
- 用户可见报告继续使用中文，不出现 JSON 附录、扁平化字段路径、英文机器标签或“暂无可用数据，需结合原始证据复核”这类伪报告占位语。
- 数据缺失时按既有可审计规则说明具体缺失项、影响范围与补充建议，不得伪造数据。

四、安全和失败策略

- Hermes Skill、脚本、日志和输出中不得保存任何 COS 长期密钥。
- 签名 URL 只用于当前任务，禁止回显或持久化到报告。
- object_key 必须与后端分配值严格相等，不允许修改、拼接或路径穿越。
- 日志中 URL 必须去掉 query string。
- artifact_upload_targets 缺少 xlsx 或 md 时，返回 status=failed、code=ARTIFACT_UPLOAD_TARGETS_REQUIRED，retryable=false。
- 新任务不允许退回共享目录，也不允许只在 Hermes 本机生成文件后声称任务完成。
- market-analysis 不存在时必须报告未安装，严禁调用运营 Skill 生成选品报告。

五、实现与验证

- 将 COS 下载/上传封装为独立 helper，只接受签名 URL，不读取 COS SecretId/SecretKey。
- 报告生成逻辑和传输逻辑分离。
- 在现有响应验证脚本中增加 artifact manifest 校验：类型完整、object_key 匹配、SHA-256 格式正确、size_bytes > 0、不含路径或签名 URL。
- 完成不调用付费 MCP 的契约测试：
  1. 有效测试文件可下载并通过 size/SHA-256 校验。
  2. SHA-256 不匹配时拒绝分析。
  3. xlsx/md 上传成功后 manifest 与实际字节一致。
  4. 缺少任一 upload target 时拒绝任务。
  5. 403/过期 URL 返回可重试的明确错误。
  6. object_key 被篡改时验证失败。
  7. 输出不包含 URL query、密钥或 local_path。
  8. 两个 Skill 路由保持严格隔离。

完成后执行 /reload-skills，并返回：
- 实际修改的 Skill 路径
- 新增/修改文件
- 最终输入输出契约
- 验证命令和结果
- market-analysis 是否已安装并可独立调用
- ai-amazon-agent 还需要配置的环境变量名称（只给变量名，不给值）
- 不要返回任何密钥、签名 URL 或完整 COS 地址
```
