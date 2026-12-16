-- Existing attempts were all home greetings. No group text or topic is stored.
ALTER TABLE activity_attempts ADD COLUMN kind TEXT NOT NULL DEFAULT 'greeting';
CREATE INDEX activity_by_kind_time ON activity_attempts(kind, started);
