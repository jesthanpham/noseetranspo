-- One like per comment per browser (the browser's vote id, stored only as a hash).
-- Not per internet connection: a whole residence or campus can sit behind one address.
CREATE TABLE comment_likes (
  comment_id INTEGER NOT NULL,
  voter_hash TEXT NOT NULL,
  author_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (comment_id, voter_hash)
);
CREATE INDEX comment_likes_voter ON comment_likes (voter_hash, created_at);
