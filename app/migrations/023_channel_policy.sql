CREATE TABLE IF NOT EXISTS channel_policy(
    session INTEGER PRIMARY KEY REFERENCES channel_sessions(id) ON DELETE CASCADE,
    options TEXT NOT NULL
);
-- Guest conversations never enter the owner's FTS, memory extraction, MCP or web history.
CREATE TABLE IF NOT EXISTS channel_history(
    id INTEGER PRIMARY KEY, session INTEGER NOT NULL REFERENCES channel_sessions(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL, speaker TEXT NOT NULL, body TEXT NOT NULL,
    created INTEGER DEFAULT(unixepoch()), UNIQUE(session,event_id,speaker)
);
CREATE INDEX IF NOT EXISTS channel_history_recent ON channel_history(session,id);
