CREATE TABLE IF NOT EXISTS subject_state (
    key TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    value TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS subject_state_revisions (
    id TEXT PRIMARY KEY,
    state_key TEXT NOT NULL,
    previous_value TEXT NOT NULL,
    previous_version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TRIGGER IF NOT EXISTS imported_messages_no_update
BEFORE UPDATE ON messages
WHEN EXISTS (
    SELECT 1 FROM conversations c
    WHERE c.id = OLD.conversation_id AND c.source != 'local'
)
BEGIN
    SELECT RAISE(ABORT, 'imported source messages are immutable');
END;

CREATE TRIGGER IF NOT EXISTS imported_messages_no_delete
BEFORE DELETE ON messages
WHEN EXISTS (
    SELECT 1 FROM conversations c
    WHERE c.id = OLD.conversation_id AND c.source != 'local'
)
BEGIN
    SELECT RAISE(ABORT, 'imported source messages are immutable');
END;
