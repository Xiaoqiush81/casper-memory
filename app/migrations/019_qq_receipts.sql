-- A replay must not spend a second model turn or resend an ambiguous reply.
CREATE TABLE qq_receipts (
    account TEXT NOT NULL,
    peer TEXT NOT NULL,
    event_id TEXT NOT NULL,
    received_at INTEGER NOT NULL DEFAULT (unixepoch()),
    state TEXT NOT NULL CHECK(state IN ('generating','failed','sending','unknown','sent')),
    PRIMARY KEY (account, peer, event_id)
);
