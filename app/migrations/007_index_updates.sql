-- Access timestamps and review status do not change searchable text.
DROP TRIGGER IF EXISTS memories_au;
CREATE TRIGGER memories_au AFTER UPDATE OF title, content ON memories
WHEN old.title IS NOT new.title OR old.content IS NOT new.content
BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, content)
    VALUES ('delete', old.rowid, old.title, old.content);
    INSERT INTO memories_fts(rowid, title, content)
    VALUES (new.rowid, new.title, new.content);
END;
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at DESC);
