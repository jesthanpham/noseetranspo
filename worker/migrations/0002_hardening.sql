-- Hardening: new-voter tracking, reports, and columns for atomic rate limiting.

ALTER TABLE rate_events ADD COLUMN scope TEXT NOT NULL DEFAULT '';
ALTER TABLE rate_events ADD COLUMN rid TEXT NOT NULL DEFAULT '';
CREATE INDEX rate_scope ON rate_events (kind, scope, created_at);
CREATE INDEX rate_created ON rate_events (created_at);
CREATE INDEX rate_rid ON rate_events (rid);

-- A voter id is chosen by the browser, so we track when each (hashed) one first showed up and from which connection.
CREATE TABLE voters (
  voter_hash TEXT PRIMARY KEY,
  author_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX voters_author ON voters (author_hash, created_at);

-- hidden: 0 = shown, 1 = removed by admin, 2 = hidden after enough reports.
CREATE TABLE reports (
  comment_id INTEGER NOT NULL,
  author_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (comment_id, author_hash)
);
CREATE INDEX reports_author ON reports (author_hash, created_at);

CREATE INDEX comments_voter ON comments (voter_hash, created_at);
