# 评论分析 RAG 向量知识库（PostgreSQL + pgvector）
#
# 基础镜像自带 pgvector 扩展，不需要另外安装。
# 首次启动（数据目录为空）时，会自动执行 init/ 目录里的脚本：
#   - 有 init/rag-kb.dump  -> 自动导入这份数据（等于开箱即用的带数据镜像）
#   - 没有                  -> 只建空库，表结构由后端启动时自动创建
#
# 说明：dump 文件不在 git 里（见 .gitignore），需要用 导出向量库数据.ps1 生成，
#       或从共享盘拷贝到 init/ 后再构建。
FROM pgvector/pgvector:pg16

COPY init/ /docker-entrypoint-initdb.d/
