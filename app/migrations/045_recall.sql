-- Cross-window recent evidence cannot use the conversation-first paging index.
CREATE INDEX idx_recent_users ON messages(created_at DESC,id DESC) WHERE role='user';
CREATE INDEX idx_active_memories ON memories(importance DESC,updated_at DESC) WHERE status='active';
