-- Only exceptions need a row. Pending drafts stay out of recall and extraction.
CREATE TABLE message_state (
    message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    state TEXT NOT NULL CHECK(state IN ('pending', 'deleted'))
);

DROP VIEW visible_messages;
CREATE VIEW chat_messages AS
SELECT m.*, s.state AS delivery FROM messages m
LEFT JOIN chatgpt_message_branches b ON b.message_id=m.id
LEFT JOIN message_state s ON s.message_id=m.id
WHERE (b.selected IS NULL OR b.selected=1) AND s.state IS NOT 'deleted';

CREATE VIEW visible_messages AS SELECT * FROM chat_messages WHERE delivery IS NULL;
