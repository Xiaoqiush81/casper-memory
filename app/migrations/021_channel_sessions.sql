CREATE TABLE IF NOT EXISTS channel_sessions (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL,
    scene TEXT NOT NULL CHECK(scene IN ('friend','group')),
    peer TEXT NOT NULL,
    chat TEXT NOT NULL UNIQUE REFERENCES conversations(id),
    alias TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0,
    UNIQUE(account,scene,peer)
);
CREATE VIEW IF NOT EXISTS web_conversations AS
SELECT c.* FROM active_conversations c
WHERE NOT EXISTS (SELECT 1 FROM channel_sessions s WHERE s.chat=c.id);
