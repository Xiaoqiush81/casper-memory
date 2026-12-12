ALTER TABLE conversations ADD COLUMN deleted_at REAL;
CREATE VIEW active_conversations AS SELECT * FROM conversations WHERE deleted_at IS NULL;

DROP VIEW chat_messages;
CREATE VIEW chat_messages AS
SELECT m.*, s.state AS delivery FROM messages m
JOIN active_conversations c ON c.id=m.conversation_id
LEFT JOIN chatgpt_message_branches b ON b.message_id=m.id
LEFT JOIN message_state s ON s.message_id=m.id
WHERE (b.selected IS NULL OR b.selected=1) AND s.state IS NOT 'deleted';
