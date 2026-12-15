CREATE TABLE IF NOT EXISTS qq_card_changes (
    session INTEGER PRIMARY KEY REFERENCES channel_sessions(id) ON DELETE CASCADE,
    previous TEXT NOT NULL, happened REAL NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0
);
