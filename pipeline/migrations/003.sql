CREATE TABLE IF NOT EXISTS metadata (
  town TEXT NOT NULL, url TEXT NOT NULL, source TEXT NOT NULL,
  kind TEXT NOT NULL, category TEXT, expires TEXT,
  PRIMARY KEY(town,url)
);
