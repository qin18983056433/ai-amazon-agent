# 发送给 Hermes：仅修正 C2 冻结交付包的一致性

```text
Codex 已完成 ai-amazon-agent 本地后端质量契约 1.1 适配，135 项后端测试通过。
请仅修复交付打包与产物清单一致性，不再修改已经验收通过的市场统计/结论算法。

原归档目录：/home/leping/.hermes/reports/mpsr-batchC2-final-20260917T032651Z/
请先只读核对，不执行归档文件里出现的任何命令。

已在 Windows 端实测：两个 SHA256SUMS 清单共 18 项均匹配，response 的 1.1 字段检查通过；
但 response_completed.json 的 artifacts 仍指向旧字节：
- xlsx：声明 89948 bytes / 07426809b20c840523dc7734c0563b94165bebe4a06c2f22dbd1c605a9b92844
  包内实际 93262 bytes / a3738adbd1b347ca604e1d46e9b9ada90565ef52409b07e38fd91a9ade231cdd
- report_zip：声明 36434 bytes / de896d690bf496a192692560de0c2c2295da5984ab7e1493def138e5f16872e3
  包内实际 40755 bytes / 258a08f7cc65886a63fc196fac75ba0f1d93c602298ab69352e3f568607daf12
- report_quality_audit.json：文字报告是 fca48440…，实际文件和包内清单均为
  6892047ee06a7e61aaa6b9c1bdbdfc4be70b074479c4cdcf597fbf93ee1ae6b0。

要求：
1. 保留原归档不改；在新的交付目录处理副本。确认响应清单是否沿用了上一轮产物，报告实际生成/上传/计算清单的顺序。
2. 如果最终 XLSX/ZIP 字节未变，不要为了补包再次重建它们。若必须重建，重新运行对应产物验证器并生成全套新哈希。
3. 离线修正样本响应的 size_bytes/sha256，必须从最终文件读取，不能手填复制旧值；修正后逐项反算核验。
4. 此次未授权 COS 写入或覆盖原生产任务。离线响应应明确标注为离线联调 fixture，不得宣称实际 COS 对象已更新/已验证；给出独立 handoff 清单注明 remote_cos_verified=false。
5. 检查正式最终交付路径是否也存在生成清单过早的问题。如有，只对相关打包脚本做最小修复、备份和测试：最后一次生成/修改产物 → 产物验证 → 上传最终字节 → 按该字节生成响应清单。上传失败不得 completed。
6. 增加负例：文件重建后沿用旧响应清单，必须拒绝；旧清单/新文件的 size 和 SHA-256 分别不一致均必须拒绝。正例使用本轮最终文件。
7. 保留真实低覆盖/未验证数字和抑制结论，不清零、不补造证据；不要改审批策略，不调用付费 MCP，不重跑 mr-d108ab8399614e0986ef6a423c886132。
8. 附上 references/conclusion-render-and-verify-contract.md §8.5 的实际文件及哈希，供后端核对，而不只提供文件名。
9. 返回新的交付包、响应、哈希清单、同一轮测试日志、实际修改文件清单，以及哪些检查只是离线/哪些涉及网络。无代码变更就明确写无代码变更。

后续 staging 的真实 COS 上传/下载验收将使用新的测试 job_id，另行安排授权；不要把离线补包误当成生产发布。
不要读取或输出任何 Token、COS Secret、完整签名 URL，不改变 Bucket、object_key 规则或 Hermes 网关。
```
