CREATE TABLE person_accounts (
    session INTEGER PRIMARY KEY REFERENCES channel_sessions(id) ON DELETE CASCADE,
    person TEXT NOT NULL,
    shared INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX person_sessions ON person_accounts(person);
ALTER TABLE bot_deliveries ADD COLUMN phase TEXT;
ALTER TABLE bot_deliveries ADD COLUMN metrics TEXT;
