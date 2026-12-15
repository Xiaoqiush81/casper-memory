-- A session identifies the bound conversation. Authors and remote ids are opaque.
CREATE TABLE IF NOT EXISTS channel_origins (
    history INTEGER PRIMARY KEY REFERENCES channel_history(id) ON DELETE CASCADE,
    sender TEXT NOT NULL,
    remote_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS channel_reference ON channel_origins(remote_id);
-- Decode old QQ wire keys once. Invalid group attribution stays unavailable.
WITH legacy AS (
    SELECT h.id, s.scene, h.event_id, substr(h.event_id,length(s.peer)+8) AS suffix
    FROM channel_history h JOIN channel_sessions s ON h.session=s.id
    WHERE h.speaker!='Casper' AND (s.scene='friend' OR h.event_id LIKE 'group:'||s.peer||':%')
)
INSERT OR IGNORE INTO channel_origins
SELECT id, CASE WHEN scene='friend' THEN '' ELSE substr(suffix,1,instr(suffix,':')-1) END,
           CASE WHEN scene='friend' THEN event_id ELSE substr(suffix,instr(suffix,':')+1) END
FROM legacy WHERE scene='friend' OR instr(suffix,':')>1;
