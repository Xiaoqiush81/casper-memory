CREATE TABLE IF NOT EXISTS qq_stickers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    asset TEXT NOT NULL REFERENCES attachments(id),
    emoji TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE(account, asset)
);
