ALTER TABLE projects ADD COLUMN history_only INTEGER NOT NULL DEFAULT 0;

CREATE TABLE extraction_reads (
    message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE
);
CREATE TRIGGER reset_extraction_after_edit AFTER UPDATE OF content ON messages
BEGIN
    DELETE FROM extraction_reads WHERE message_id=NEW.id;
END;
