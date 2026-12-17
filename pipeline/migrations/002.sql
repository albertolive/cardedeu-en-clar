CREATE TABLE IF NOT EXISTS rejected_notes (
  town TEXT NOT NULL, digest TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(town,digest)
);
