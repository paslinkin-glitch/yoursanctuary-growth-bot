CREATE TABLE IF NOT EXISTS webhook_config (
  id INTEGER PRIMARY KEY CHECK (id=1),
  admin TEXT NOT NULL,
  secret TEXT NOT NULL,
  bridge_key TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_items (
  kind TEXT NOT NULL CHECK (kind IN ('ref','draft','test')),
  item TEXT NOT NULL,
  choice TEXT CHECK (choice IN ('yes','no')),
  update_id INTEGER UNIQUE,
  synced INTEGER NOT NULL DEFAULT 0 CHECK (synced IN (0,1)),
  PRIMARY KEY (kind, item)
);

CREATE INDEX IF NOT EXISTS review_sync_queue
  ON review_items(synced, update_id) WHERE choice IS NOT NULL;
