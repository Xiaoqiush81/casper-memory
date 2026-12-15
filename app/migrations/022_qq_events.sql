CREATE TABLE IF NOT EXISTS qq_inbox (
    seq INTEGER PRIMARY KEY,
    account TEXT NOT NULL, peer TEXT NOT NULL, event_id TEXT NOT NULL,
    chat TEXT NOT NULL, body TEXT NOT NULL, arrived REAL NOT NULL,
    UNIQUE(account,peer,event_id)
);
CREATE TABLE IF NOT EXISTS qq_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL, peer TEXT NOT NULL, event_id TEXT NOT NULL,
    chat TEXT NOT NULL, arrived REAL NOT NULL, details TEXT NOT NULL DEFAULT '{}',
    UNIQUE(account,peer,event_id),
    FOREIGN KEY(account,peer,event_id) REFERENCES qq_receipts(account,peer,event_id)
);
CREATE INDEX IF NOT EXISTS qq_events_age ON qq_events(arrived);
