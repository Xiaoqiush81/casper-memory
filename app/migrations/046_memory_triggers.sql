ALTER TABLE memories ADD COLUMN triggers TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_memories_active_triggers ON memories(status) WHERE status = 'active' AND triggers != '';
