-- Private visitor count: one row per browser per Toronto calendar day. Only salted hashes are stored.
CREATE TABLE visits (
  day TEXT NOT NULL,          -- YYYY-MM-DD in America/Toronto
  voter_hash TEXT NOT NULL,   -- the browser's vote id, hashed
  author_hash TEXT NOT NULL,  -- the connection, hashed; only used to cap new rows per day
  PRIMARY KEY (day, voter_hash)
);
CREATE INDEX visits_author ON visits (day, author_hash);
