ALTER TABLE qq_space_actions ADD COLUMN summary TEXT NOT NULL DEFAULT '';

CREATE TABLE activity_usage (
    day TEXT NOT NULL, kind TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
    calls INTEGER NOT NULL, input_tokens INTEGER NOT NULL,
    cached_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
    PRIMARY KEY(day,kind,provider,model)
);
