CREATE TABLE IF NOT EXISTS qq_previous_signature (
    change_id INTEGER PRIMARY KEY REFERENCES qq_changes(id) ON DELETE CASCADE,
    signature TEXT NOT NULL
);
