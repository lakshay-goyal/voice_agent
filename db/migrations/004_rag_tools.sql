-- =====================================================================
--  004 - RAG on pgvector + secure tool gateway
--
--  Diagram: "Secure Tool Gateway - RAG / commerce / actions, Authorize + execute"
--           "Tenant-scoped RAG / state" -> PostgreSQL + pgvector
--           note: "persist results and side-effect idempotency"
--
--  1. pgvector extension + knowledge_chunks: every article is split into
--     ~500 character chunks, each with an embedding (vector(256), matches
--     EMBEDDING_DIMENSIONS). Searched by cosine distance, always per tenant.
--  2. knowledge_articles.storage_key: uploaded documents live in object
--     storage; the database only keeps the key.
--  3. tenant_tool_permissions: which tools a tenant may use. A missing row
--     means DENIED (fail closed). Both demo tenants get every tool.
--  4. support_tickets.tool_invocation_id UNIQUE: a retried tool call can
--     never create a second ticket.
-- =====================================================================


-- ---------------------------------------------------------------------
--  1. Embeddings
-- ---------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE knowledge_chunks (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL REFERENCES tenants(id),
    article_id   UUID NOT NULL REFERENCES knowledge_articles(id) ON DELETE CASCADE,
    chunk_index  INT  NOT NULL,              -- 0, 1, 2 ... in reading order
    content      TEXT NOT NULL,
    embedding    vector(256) NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (article_id, chunk_index)         -- re-indexing never duplicates a chunk
);
CREATE INDEX idx_knowledge_chunks_tenant ON knowledge_chunks (tenant_id);

-- HNSW = fast approximate nearest-neighbour index; vector_cosine_ops matches
-- the `<=>` (cosine distance) operator used by the search query.
CREATE INDEX idx_knowledge_chunks_embedding
    ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);


-- ---------------------------------------------------------------------
--  2. Uploaded documents
-- ---------------------------------------------------------------------
ALTER TABLE knowledge_articles ADD COLUMN storage_key TEXT;


-- ---------------------------------------------------------------------
--  3. Tool permissions per tenant (fail closed: no row = not allowed)
-- ---------------------------------------------------------------------
CREATE TABLE tenant_tool_permissions (
    tenant_id   UUID NOT NULL REFERENCES tenants(id),
    tool_name   TEXT NOT NULL,
    allowed     BOOLEAN NOT NULL DEFAULT false,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, tool_name)
);

INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
SELECT tenant.id, tool.tool_name, true
FROM tenants tenant
CROSS JOIN (VALUES
    ('search_knowledge_base'),
    ('get_customer_profile'),
    ('get_call_history'),
    ('create_support_ticket'),
    ('schedule_callback'),
    ('transfer_to_human'),
    ('lookup_order'),
    ('get_product_info'),
    ('lookup_commerce_customer')
) AS tool (tool_name)
WHERE tenant.id IN ('00000000-0000-0000-0000-000000000001', '00000000-0000-0000-0000-000000000002')
ON CONFLICT (tenant_id, tool_name) DO NOTHING;


-- ---------------------------------------------------------------------
--  4. Side-effect idempotency for tools
-- ---------------------------------------------------------------------
ALTER TABLE support_tickets
    ADD COLUMN tool_invocation_id UUID UNIQUE REFERENCES tool_invocations(id);

-- The gateway looks up duplicates by (tenant, provider tool call id).
CREATE INDEX idx_tool_invocations_tenant_provider_id
    ON tool_invocations (tenant_id, provider_tool_call_id);
