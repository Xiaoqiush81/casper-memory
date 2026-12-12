-- Local renames and replies change updated_at independently of ChatGPT.
ALTER TABLE conversations ADD COLUMN source_updated_at REAL;
UPDATE conversations SET source_updated_at = (
    SELECT MAX(created_at) FROM messages
    WHERE conversation_id=conversations.id AND external_id IS NOT NULL
) WHERE source='chatgpt';
