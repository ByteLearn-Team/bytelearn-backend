-- Reproducible schema for BytLearn's primary RAG passage & embedding store on PostgreSQL + pgvector.
-- Matches the live Aiven PostgreSQL `public.bytelearn_documents` table (1,874 rows across all 79 chapters).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS bytelearn_documents (
    id UUID PRIMARY KEY,
    content TEXT NOT NULL,
    embedding vector(384) NOT NULL,
    metadata JSONB,
    chapter_id INTEGER,
    chapter_name TEXT,
    subject TEXT,
    class_id INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS bytelearn_documents_embedding_idx
    ON bytelearn_documents USING ivfflat (embedding vector_cosine_ops) WITH (lists = '100');

CREATE INDEX IF NOT EXISTS idx_chapter_id ON bytelearn_documents USING btree (chapter_id);
CREATE INDEX IF NOT EXISTS idx_class_id ON bytelearn_documents USING btree (class_id);
CREATE INDEX IF NOT EXISTS idx_subject ON bytelearn_documents USING btree (subject);
