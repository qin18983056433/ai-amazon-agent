# COS Upload / Artifact Service

该服务在 Linux Compose 内部运行，负责图片持久化，以及市场调研私有 COS
对象的签名和完整性校验。生产和 staging 的 API 通过
`http://cos-upload:8899` 访问，服务不映射宿主机端口。

## 市场调研对象键白名单

`job_id` 必须严格匹配 `mr-[0-9a-f]{32}`。报告目录只允许以下对象：

- `market-research/{job_id}/reports/raw.xlsx`
- `market-research/{job_id}/reports/cleaned.xlsx`
- `market-research/{job_id}/reports/review.xlsx`
- `market-research/{job_id}/reports/report.xlsx`
- `market-research/{job_id}/reports/report.md`

输入文件继续只允许：

- `market-research/{job_id}/inputs/[A-Za-z0-9._-]+`

不允许任意 `reports/*.xlsx`、多层报告目录、绝对路径、反斜杠、`.`/`..`
路径段、错误前缀或非法 `job_id`。

## 安全约束

- `/internal/artifacts/presign` 和 `/internal/artifacts/verify` 必须使用 Bearer Token。
- 市场调研私有 Bucket 不得与公开图片 Bucket 相同。
- 签名方法只允许 `GET` 和 `PUT`。
- COS Secret 和内部 Token 只从 `deploy/linux/.env` 注入，不得写入代码或镜像。

## 测试

```bash
python -m unittest -v test_market_research_keys.py
```
