-- At most one unpublished private draft per owner session.
CREATE TABLE IF NOT EXISTS space_proposals (
    session INTEGER PRIMARY KEY REFERENCES channel_sessions(id) ON DELETE CASCADE,
    revision TEXT NOT NULL DEFAULT (lower(hex(randomblob(16)))),
    body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 500),
    created INTEGER NOT NULL DEFAULT (unixepoch())
);
