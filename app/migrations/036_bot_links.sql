-- account keys in channel_sessions are scoped by adapter and authenticated bot id.
CREATE TABLE bot_links (
    account TEXT PRIMARY KEY,
    owner_session INTEGER UNIQUE REFERENCES channel_sessions(id),
    enabled INTEGER NOT NULL DEFAULT 1,
    actions INTEGER NOT NULL DEFAULT 0,
    worker TEXT NOT NULL DEFAULT 'disabled',
    progress INTEGER NOT NULL DEFAULT 1,
    media INTEGER NOT NULL DEFAULT 1,
    cursor INTEGER,
    revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE bot_deliveries (
    session INTEGER NOT NULL REFERENCES channel_sessions(id),
    remote TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'queued',
    payload TEXT,
    arrived INTEGER NOT NULL DEFAULT (unixepoch()),
    elapsed INTEGER,
    cached INTEGER,
    tokens INTEGER,
    PRIMARY KEY (session, remote)
);
CREATE INDEX bot_pending ON bot_deliveries(state, arrived);
