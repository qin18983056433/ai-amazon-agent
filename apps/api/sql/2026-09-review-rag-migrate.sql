-- RAG compatibility migration.
-- Preserves review_documents/review_chunks text and backs up old vectors.
-- Run once against the RAG database, then call /review-rag/reembed.

BEGIN;

ALTER TABLE review_documents
    ADD COLUMN IF NOT EXISTS market VARCHAR(128) NULL;

ALTER TABLE asin_variants
    ADD COLUMN IF NOT EXISTS dynamic_attributes JSONB NULL;

-- Preserve any existing vectors before changing dimensions. The original text
-- remains in review_chunks and is never removed.
CREATE TABLE IF NOT EXISTS review_chunks_embedding_backup AS
SELECT id, review_id, embedding_model, embedding_dim, embedding,
       embedding_status, NOW() AS backed_up_at
FROM review_chunks
WHERE embedding IS NOT NULL;

-- The configured qwen3-embedding model returns 4096 dimensions. Existing
-- vectors are intentionally marked pending and regenerated from text.
UPDATE review_chunks
SET embedding = NULL,
    embedding_dim = NULL,
    embedding_status = 'pending'
WHERE embedding IS NOT NULL OR embedding_status = 'ready';

ALTER TABLE review_chunks
    ALTER COLUMN embedding TYPE vector(4096)
    USING NULL::vector(4096);

-- One logical review across shared parent/child pools. This is a read-only
-- view; source rows remain available for ASIN-level analysis.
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

CREATE INDEX IF NOT EXISTS idx_review_documents_market
    ON review_documents (market);

COMMIT;
