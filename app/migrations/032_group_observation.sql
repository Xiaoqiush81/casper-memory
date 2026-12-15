-- Only aggregate local decisions. No text, author or model request.
CREATE TABLE IF NOT EXISTS group_observation (
    session INTEGER PRIMARY KEY REFERENCES channel_sessions(id) ON DELETE CASCADE,
    seen INTEGER NOT NULL,
    interested INTEGER NOT NULL
);
