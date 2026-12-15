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

-- Additive private agent queue. Never store credentials, user profiles, or public chat content.
CREATE TABLE IF NOT EXISTS agent_tasks (
  update_id INTEGER PRIMARY KEY,
  prompt TEXT NOT NULL CHECK(length(prompt) BETWEEN 1 AND 1500),
  status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','drafted','delivered','blocked')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  result_path TEXT,
  commit_sha TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS agent_task_status ON agent_tasks(status,update_id);
