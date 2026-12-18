CREATE INDEX IF NOT EXISTS idx_messages_role_time
ON messages(role, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_memories_status_priority
ON memories(status, importance DESC, updated_at DESC);

CREATE TABLE IF NOT EXISTS cache_checkpoints (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    route TEXT NOT NULL,
    model TEXT NOT NULL,
    system_hash TEXT NOT NULL,
    prefix_hash TEXT NOT NULL,
    anchor_message_id TEXT NOT NULL DEFAULT '',
    history_start TEXT NOT NULL DEFAULT '',
    pair_count INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS message_images (
    message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    attachment_id TEXT NOT NULL REFERENCES attachments(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(message_id, attachment_id)
);

CREATE INDEX IF NOT EXISTS idx_message_images_conv_time
ON message_images(conversation_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_message_images_time
ON message_images(created_at DESC);

CREATE TABLE IF NOT EXISTS conversation_compactions (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    covered_count INTEGER NOT NULL,
    covered_until_id TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    summary_version INTEGER NOT NULL DEFAULT 1,
    mode TEXT NOT NULL DEFAULT 'summary',
    payload_json TEXT NOT NULL DEFAULT '[]',
    summary_text TEXT NOT NULL DEFAULT '',
    token_count INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_notes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('thought', 'todo', 'topic')),
    conversation_id TEXT,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'done', 'dismissed')),
    source_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_notes_status
ON activity_notes(status, created_at DESC);

ALTER TABLE api_usage ADD COLUMN saved_cost_usd REAL;
