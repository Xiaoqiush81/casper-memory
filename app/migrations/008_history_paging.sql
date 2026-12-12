DROP INDEX IF EXISTS idx_conversations_updated;
CREATE INDEX idx_conversations_updated ON conversations(updated_at DESC, id DESC);
