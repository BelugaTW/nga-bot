-- Run explicitly on a new database. Existing counts are never replaced.
CREATE TABLE IF NOT EXISTS nword_stats (
    user_id BIGINT PRIMARY KEY,
    count BIGINT NOT NULL DEFAULT 0 CHECK (count >= 0)
);

-- Existing installations using INTEGER can upgrade explicitly after a backup:
-- ALTER TABLE nword_stats ALTER COLUMN user_id TYPE BIGINT;
-- ALTER TABLE nword_stats ALTER COLUMN count TYPE BIGINT;
