-- Only in-flight or interrupted replies have rows. Keep the original in chat_messages.
CREATE TABLE IF NOT EXISTS delivery_progress (
    message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    confirmed_chars INTEGER NOT NULL DEFAULT 0 CHECK (confirmed_chars >= 0)
);

DROP VIEW IF EXISTS visible_messages;
CREATE VIEW visible_messages AS
SELECT m.id, m.conversation_id, m.external_id, m.parent_external_id, m.role,
       CASE WHEN p.message_id IS NULL THEN m.content
            ELSE substr(m.content, 1, p.confirmed_chars) END AS content,
       m.created_at, m.metadata_json, m.delivery
FROM chat_messages m LEFT JOIN delivery_progress p ON p.message_id=m.id
WHERE m.delivery IS NULL AND p.confirmed_chars IS NOT 0;
