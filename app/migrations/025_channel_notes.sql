-- Reviewed excerpts stay attached to their source, including on expiry and recall.
CREATE TABLE IF NOT EXISTS channel_notes (
    source INTEGER PRIMARY KEY REFERENCES channel_history(id) ON DELETE CASCADE,
    member TEXT NOT NULL, note TEXT NOT NULL CHECK(length(note) BETWEEN 1 AND 320)
);
