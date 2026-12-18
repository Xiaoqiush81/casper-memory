CREATE INDEX IF NOT EXISTS idx_messages_role_time ON messages(role, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_memories_status_priority ON memories(status, importance DESC, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_images ON messages(conversation_id, created_at DESC) WHERE metadata_json LIKE '%"image/%';
ALTER TABLE api_usage ADD COLUMN saved_cost_usd REAL;
