-- Existing database upgrade:
-- 1. dedup view must use the same author scope as the unique fingerprint index
-- 2. keyword similarity needs a trigram GIN index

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

CREATE INDEX IF NOT EXISTS idx_review_chunks_text_normalized_trgm
    ON review_chunks USING gin (text_normalized gin_trgm_ops);

-- Preserve any historical embedding backup table. Backup retention is an
-- operator decision, not an implicit side effect of an index migration.
