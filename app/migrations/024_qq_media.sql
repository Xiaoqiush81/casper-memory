CREATE TABLE IF NOT EXISTS qq_media (
    seq INTEGER PRIMARY KEY REFERENCES qq_inbox(seq) ON DELETE CASCADE,
    refs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qq_looks (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL,
    nickname TEXT NOT NULL,
    signature TEXT NOT NULL,
    avatar TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    used REAL
);
CREATE TABLE IF NOT EXISTS qq_changes (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL,
    look INTEGER NOT NULL,
    previous_name TEXT NOT NULL,
    happened REAL NOT NULL,
    result TEXT NOT NULL DEFAULT 'unknown'
);
