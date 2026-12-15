-- No post text, third-party ids, URLs or images in the delivery log.
CREATE TABLE IF NOT EXISTS qq_space_actions (
    account TEXT NOT NULL,
    request_id TEXT NOT NULL,
    action TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('unknown','accepted','confirmed')),
    created INTEGER NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY(account,request_id)
);
