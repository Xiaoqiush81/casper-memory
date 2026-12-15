-- A replay of the same turn must not repeat external side effects.
CREATE TABLE IF NOT EXISTS action_receipts (
    request_id TEXT NOT NULL,
    action TEXT NOT NULL,
    created INTEGER NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY(request_id,action)
);

CREATE TABLE IF NOT EXISTS qq_owner_quotes (
    seq INTEGER PRIMARY KEY REFERENCES qq_inbox(seq) ON DELETE CASCADE,
    remote TEXT NOT NULL
);
