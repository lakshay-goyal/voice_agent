-- =====================================================================
--  012 - real semantic embeddings (384 dimensions)
-- =====================================================================
--  Until now chunks were embedded with the local "hashing" provider into
--  vector(256). The stack now uses a real sentence-transformer model
--  (sentence-transformers/all-MiniLM-L6-v2 via the embedding-service),
--  which returns 384 numbers per text.
--
--  1. knowledge_chunks are DERIVED data (article text + model), so we simply
--     delete them; the API re-embeds every article at start-up.
--  2. pgvector cannot change the length of a column that has an index on it,
--     so: drop the HNSW index, change the type, create the index again.
--  3. `embedding_model` remembers WHICH model made each vector. Vectors from
--     two different models must never be compared, so the API re-embeds
--     articles whose chunks came from another model.
-- =====================================================================

DROP INDEX IF EXISTS idx_knowledge_chunks_embedding;

DELETE FROM knowledge_chunks;

ALTER TABLE knowledge_chunks
    ALTER COLUMN embedding TYPE vector(384);

ALTER TABLE knowledge_chunks
    ADD COLUMN IF NOT EXISTS embedding_model TEXT;

-- Same cosine index as migration 004, now for 384 dimensions.
CREATE INDEX idx_knowledge_chunks_embedding
    ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);

-- Start-up re-indexing looks for articles whose chunks have another model.
CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_article_model
    ON knowledge_chunks (article_id, embedding_model);
