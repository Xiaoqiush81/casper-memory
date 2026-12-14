ALTER TABLE push_subscriptions ADD COLUMN style TEXT NOT NULL DEFAULT 'private';

CREATE TABLE activity_attempts (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    started REAL NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'pending',
    message_id TEXT
);
CREATE INDEX activity_by_day ON activity_attempts(day);
