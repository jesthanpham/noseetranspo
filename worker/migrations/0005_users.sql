-- Running total of users: one row per browser that ever visited, voted or commented. Only salted hashes are stored.
-- Rows and times are never cleared, so removing a vote or deleting a comment does not lower the totals.
CREATE TABLE users (
  voter_hash TEXT PRIMARY KEY,
  author_hash TEXT NOT NULL,    -- the connection at first sight, hashed
  first_seen INTEGER NOT NULL,  -- unix seconds, as are the three below
  visited_at INTEGER,           -- first time each happened; NULL if never
  voted_at INTEGER,
  commented_at INTEGER
);
CREATE INDEX users_author ON users (author_hash);

-- Backfill from what is already stored. A browser found in more than one place ends up as one row.
INSERT INTO users (voter_hash, author_hash, first_seen, voted_at)
SELECT voter_hash, author_hash, created_at, created_at FROM voters WHERE true;

-- With a single MIN(), SQLite takes author_hash from the same row as the earliest time.
INSERT INTO users (voter_hash, author_hash, first_seen, commented_at)
SELECT voter_hash, author_hash, MIN(created_at), MIN(created_at) FROM comments WHERE voter_hash != '' GROUP BY voter_hash
ON CONFLICT(voter_hash) DO UPDATE SET
  author_hash = CASE WHEN excluded.first_seen < users.first_seen THEN excluded.author_hash ELSE users.author_hash END,
  first_seen = MIN(users.first_seen, excluded.first_seen),
  commented_at = excluded.commented_at;

-- visits only keeps a day, so visited_at is 00:00 UTC of that day (the evening before in Ottawa).
INSERT INTO users (voter_hash, author_hash, first_seen, visited_at)
SELECT voter_hash, author_hash, CAST(strftime('%s', MIN(day)) AS INTEGER), CAST(strftime('%s', MIN(day)) AS INTEGER)
FROM visits WHERE true GROUP BY voter_hash
ON CONFLICT(voter_hash) DO UPDATE SET
  author_hash = CASE WHEN excluded.first_seen < users.first_seen THEN excluded.author_hash ELSE users.author_hash END,
  first_seen = MIN(users.first_seen, excluded.first_seen),
  visited_at = excluded.visited_at;
