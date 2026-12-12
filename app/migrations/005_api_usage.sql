CREATE TABLE IF NOT EXISTS api_usage (
    id TEXT PRIMARY KEY,
    conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_api_usage_created_at ON api_usage(created_at);

