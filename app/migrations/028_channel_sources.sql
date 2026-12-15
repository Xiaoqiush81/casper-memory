-- SQLite can reuse history row ids after a recall. Source identity must survive edits.
CREATE TABLE IF NOT EXISTS channel_sources (
    history INTEGER PRIMARY KEY REFERENCES channel_history(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16)))),
    revision TEXT NOT NULL DEFAULT (lower(hex(randomblob(16))))
);
INSERT OR IGNORE INTO channel_sources(history) SELECT id FROM channel_history;
CREATE TRIGGER IF NOT EXISTS channel_source_insert AFTER INSERT ON channel_history
BEGIN
    INSERT INTO channel_sources(history) VALUES (NEW.id);
END;
