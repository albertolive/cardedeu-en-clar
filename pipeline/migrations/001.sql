CREATE TABLE IF NOT EXISTS versions (
  town TEXT NOT NULL, url TEXT NOT NULL, revision INTEGER NOT NULL,
  digest TEXT NOT NULL, seen TEXT NOT NULL, published TEXT, title TEXT NOT NULL,
  parent TEXT, excerpt TEXT NOT NULL, chars INTEGER NOT NULL,
  PRIMARY KEY(town,url,revision)
);
CREATE INDEX IF NOT EXISTS period ON versions(town,seen);
CREATE INDEX IF NOT EXISTS contents ON versions(town,digest);
CREATE TABLE IF NOT EXISTS checks (
  town TEXT NOT NULL, url TEXT NOT NULL, last_ok TEXT,
  checked TEXT NOT NULL, error TEXT,
  PRIMARY KEY(town,url)
);
CREATE TABLE IF NOT EXISTS summaries (
  town TEXT NOT NULL, digest TEXT NOT NULL, model TEXT NOT NULL,
  created TEXT NOT NULL, summary TEXT NOT NULL, PRIMARY KEY(town,digest)
);
CREATE TABLE IF NOT EXISTS quota (
  day TEXT PRIMARY KEY, attempts INTEGER NOT NULL
);
