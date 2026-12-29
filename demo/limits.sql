CREATE TABLE IF NOT EXISTS demo_limits (
    bucket TEXT PRIMARY KEY,
    expires BIGINT NOT NULL,
    hits INTEGER NOT NULL
);
