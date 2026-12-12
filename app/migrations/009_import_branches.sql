-- Derived import selection; source messages remain immutable and searchable.
CREATE TABLE chatgpt_message_branches (
    message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    selected INTEGER NOT NULL CHECK(selected IN (0, 1))
);

CREATE VIEW visible_messages AS
SELECT m.* FROM messages m
LEFT JOIN chatgpt_message_branches b ON b.message_id = m.id
WHERE b.selected IS NULL OR b.selected = 1;
