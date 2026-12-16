-- No application functions in persistent triggers. Plain SQLite clients and the
-- immutability guards must keep working even when the tokenizer isn't loaded.
CREATE VIRTUAL TABLE history_terms USING fts5(terms, content='', contentless_delete=1, detail=none);
INSERT INTO history_terms(rowid,terms) SELECT rowid,history_tokens(content) FROM messages;
CREATE TABLE history_dirty (id INTEGER PRIMARY KEY);
CREATE TRIGGER history_terms_ai AFTER INSERT ON messages BEGIN
    INSERT OR IGNORE INTO history_dirty VALUES(new.rowid);
END;
CREATE TRIGGER history_terms_ad AFTER DELETE ON messages BEGIN
    DELETE FROM history_terms WHERE rowid=old.rowid;
    DELETE FROM history_dirty WHERE id=old.rowid;
END;
CREATE TRIGGER history_terms_au AFTER UPDATE OF content ON messages WHEN old.content IS NOT new.content BEGIN
    DELETE FROM history_terms WHERE rowid=old.rowid;
    INSERT OR IGNORE INTO history_dirty VALUES(new.rowid);
END;
