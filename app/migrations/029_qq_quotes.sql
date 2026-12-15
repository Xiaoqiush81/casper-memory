-- A recall deletes this reference even while the reply waits in the queue.
CREATE TABLE IF NOT EXISTS qq_quotes (
    seq INTEGER PRIMARY KEY REFERENCES qq_inbox(seq) ON DELETE CASCADE,
    token TEXT NOT NULL REFERENCES channel_sources(token) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS qq_quotes_source ON qq_quotes(token);
CREATE INDEX IF NOT EXISTS qq_events_chat_time ON qq_events(chat,arrived);

-- An already attempted reminder must not be retried under its new name on upgrade.
-- Guest history used integer row ids. Owner messages use their own stable text ids.
INSERT OR IGNORE INTO qq_receipts(account,peer,event_id,received_at,state)
SELECT r.account,r.peer,'idle:' || s.scene || ':' || coalesce(src.token,m.id),
       r.received_at,r.state
FROM qq_receipts r JOIN channel_sessions s USING(account,peer)
LEFT JOIN channel_history h ON h.session=s.id AND h.id=substr(r.event_id,6)
LEFT JOIN channel_sources src ON src.history=h.id
LEFT JOIN messages m ON m.conversation_id=s.chat AND m.id=substr(r.event_id,6)
WHERE r.event_id LIKE 'idle:%' AND instr(substr(r.event_id,6),':')=0
  AND (src.token IS NOT NULL OR m.id IS NOT NULL);
