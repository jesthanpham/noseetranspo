CREATE TABLE votes (
  route TEXT NOT NULL,
  voter TEXT NOT NULL,
  vote INTEGER NOT NULL CHECK (vote IN (1, -1)),
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (route, voter)
);

CREATE TABLE comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  route TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  author_hash TEXT NOT NULL,
  voter_hash TEXT NOT NULL DEFAULT '',
  hidden INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX comments_route_created ON comments (route, created_at);
CREATE INDEX comments_created ON comments (created_at);
CREATE INDEX comments_author ON comments (author_hash, created_at);

-- Rate limiting. Only salted hashes are stored, never an IP or a raw voter id.
CREATE TABLE rate_events (
  kind TEXT NOT NULL,
  author_hash TEXT NOT NULL,
  voter_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX rate_author ON rate_events (kind, author_hash, created_at);
CREATE INDEX rate_voter ON rate_events (kind, voter_hash, created_at);
