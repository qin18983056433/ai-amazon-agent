-- Convert review embeddings to halfvec and truncate the model's 4096
-- dimensions to 4000 so pgvector HNSW can index them. The model still emits
-- 4096 values; ingestion/query code keeps the first storage_dim values.

ALTER TABLE review_chunks
    ALTER COLUMN embedding TYPE halfvec(4000)
    USING subvector(embedding, 1, 4000)::halfvec(4000);

UPDATE review_chunks SET embedding_dim = 4000 WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_review_chunks_embedding_hnsw
    ON review_chunks USING hnsw (embedding halfvec_cosine_ops);
