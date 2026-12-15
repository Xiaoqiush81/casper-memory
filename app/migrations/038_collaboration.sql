-- A report expires with its originating request (including recall and memory opt-out).
CREATE TABLE collaboration_reports (
    request INTEGER PRIMARY KEY REFERENCES channel_history(id) ON DELETE CASCADE,
    workspace TEXT NOT NULL,
    summary TEXT NOT NULL,
    completed INTEGER NOT NULL DEFAULT (unixepoch())
);
