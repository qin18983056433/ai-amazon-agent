-- =====================================================================
-- 评论分析 RAG 知识库建表脚本
-- PostgreSQL + pgvector
--
-- 前置条件：pgvector 扩展必须已安装（Windows 原生 PG 需先装 pgvector，
--   docker 用 pgvector/pgvector:pg16 镜像）。未装时本脚本在
--   CREATE EXTENSION 处失败，RAG 服务应降级为关键词检索。
-- 幂等：全部使用 IF NOT EXISTS，可重复执行。
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS vector;
-- pg_trgm 是内置扩展，用于关键词相似度检索（similarity），无需装二进制
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------
-- 1. review_documents：评论原始事实表（唯一事实来源，只追加不覆盖）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS review_documents (
    id                  SERIAL PRIMARY KEY,
    source_review_id    VARCHAR(128) NULL,          -- 来源平台评论 ID
    source_name         VARCHAR(64)  NOT NULL,       -- MCP / XLSX / 人工导入
    parent_asin         VARCHAR(16)  NULL,
    asin                VARCHAR(16)  NOT NULL,
    review_title        TEXT         NULL,
    review_body         TEXT         NOT NULL,       -- 评论正文原文，禁止改写
    review_rating       NUMERIC(2,1) NULL,
    review_date         DATE         NULL,
    verified_purchase   BOOLEAN      NULL,
    raw_payload         JSONB        NULL,           -- 来源返回完整 JSON
    market              VARCHAR(128) NULL,          -- 市场细分标识（可选）
    content_hash        VARCHAR(64)  NOT NULL,       -- sha256(title+body)，去重兜底键
    first_seen_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_seen_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    source_version      VARCHAR(128) NULL,           -- 下载批次 / 任务 ID
    is_deleted_source   BOOLEAN      NOT NULL DEFAULT FALSE,
    workspace_id        VARCHAR(64)  NULL            -- 多用户隔离（可选）
);
ALTER TABLE review_documents ADD COLUMN IF NOT EXISTS market VARCHAR(128) NULL;

-- 去重：优先 source_name + source_review_id + asin（来源有评论 ID 时）
CREATE UNIQUE INDEX IF NOT EXISTS uq_review_documents_source_key
    ON review_documents (source_name, source_review_id, asin)
    WHERE source_review_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_review_documents_asin        ON review_documents (asin);
CREATE INDEX IF NOT EXISTS idx_review_documents_parent_asin ON review_documents (parent_asin);
CREATE INDEX IF NOT EXISTS idx_review_documents_date        ON review_documents (review_date);
CREATE INDEX IF NOT EXISTS idx_review_documents_content_hash ON review_documents (content_hash);
CREATE INDEX IF NOT EXISTS idx_review_documents_market ON review_documents (market);

DROP VIEW IF EXISTS review_documents_dedup;
CREATE VIEW review_documents_dedup AS
SELECT DISTINCT ON (
           COALESCE(parent_asin, asin),
           content_hash,
           COALESCE(raw_payload->>'author', '')
       )
       id, source_review_id, source_name, parent_asin, asin,
       review_title, review_body, review_rating, review_date,
       verified_purchase, raw_payload, content_hash,
       first_seen_at, last_seen_at, source_version,
       is_deleted_source, workspace_id, market
FROM review_documents
ORDER BY COALESCE(parent_asin, asin), content_hash,
         COALESCE(raw_payload->>'author', ''),
         last_seen_at DESC, id DESC;

-- ---------------------------------------------------------------------
-- 2. review_chunks：检索片段。主策略 = 一条评论一个 chunk（review_id 唯一）。
--    chunk_no 保留以支持未来超长评论兜底切分，常规恒为 1。
--    embedding 列用原生 SQL 读写，不入 ORM 映射。
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS review_chunks (
    id                  SERIAL PRIMARY KEY,
    review_id           INTEGER NOT NULL REFERENCES review_documents(id) ON DELETE CASCADE,
    chunk_no            INTEGER NOT NULL DEFAULT 1,
    text_original       TEXT    NOT NULL,            -- 原始片段文本
    text_normalized     TEXT    NOT NULL,            -- 用于检索的规范化文本
    embedding           halfvec(4000) NULL,          -- 4096 维模型截断到 4000，便于 HNSW
    embedding_model     VARCHAR(64)  NULL,
    embedding_dim       INTEGER      NULL,
    embedding_status    VARCHAR(16)  NOT NULL DEFAULT 'pending',  -- pending/ready/failed
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 主策略：一条评论一个 chunk（唯一约束）
CREATE UNIQUE INDEX IF NOT EXISTS uq_review_chunks_one_per_review
    ON review_chunks (review_id);

CREATE INDEX IF NOT EXISTS idx_review_chunks_review_id ON review_chunks (review_id);

-- 关键词相似度检索：similarity(text_normalized, query) 的 GIN 索引
CREATE INDEX IF NOT EXISTS idx_review_chunks_text_normalized_trgm
    ON review_chunks USING gin (text_normalized gin_trgm_ops);

-- halfvec(4000) 在 pgvector HNSW 的 4000 维上限内。
CREATE INDEX IF NOT EXISTS idx_review_chunks_embedding_hnsw
    ON review_chunks USING hnsw (embedding halfvec_cosine_ops);

-- ---------------------------------------------------------------------
-- 3. asin_variants：变体属性（来源 + 置信度）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS asin_variants (
    id                  SERIAL PRIMARY KEY,
    parent_asin         VARCHAR(16) NULL,
    asin                VARCHAR(16) NOT NULL,
    shape               VARCHAR(64) NULL,
    length              VARCHAR(64) NULL,
    thickness           VARCHAR(64) NULL,
    pack_count          VARCHAR(64) NULL,
    color               VARCHAR(64) NULL,
    raw_size_text       TEXT        NULL,
    attribute_source    VARCHAR(64) NULL,   -- MCP变体/MCP详情/标题补充/人工确认
    attribute_confidence VARCHAR(16) NULL,
    source_payload      JSONB       NULL,
    dynamic_attributes  JSONB       NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (asin)
);
ALTER TABLE asin_variants ADD COLUMN IF NOT EXISTS dynamic_attributes JSONB NULL;

-- ---------------------------------------------------------------------
-- 4. review_fetch_batches：下载批次统计（缓存过期判断）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS review_fetch_batches (
    id                  SERIAL PRIMARY KEY,
    batch_id            VARCHAR(128) NULL,
    job_id              VARCHAR(128) NULL,
    asin_scope          TEXT        NULL,
    requested_at        TIMESTAMPTZ NULL,
    completed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_name         VARCHAR(64) NOT NULL,
    raw_count           INTEGER NOT NULL DEFAULT 0,
    inserted_count      INTEGER NOT NULL DEFAULT 0,
    duplicate_count     INTEGER NOT NULL DEFAULT 0,
    updated_count       INTEGER NOT NULL DEFAULT 0,
    error_count         INTEGER NOT NULL DEFAULT 0,
    status              VARCHAR(32) NOT NULL DEFAULT 'completed'
);
