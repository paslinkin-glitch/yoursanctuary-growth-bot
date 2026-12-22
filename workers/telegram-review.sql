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

CREATE TABLE IF NOT EXISTS agent_drafts (
  draft_id TEXT PRIMARY KEY,
  task_update_id INTEGER,
  kind TEXT NOT NULL CHECK(kind IN ('text','photo','video')),
  caption TEXT NOT NULL DEFAULT '',
  artifact_path TEXT,
  admin_message_id INTEGER,
  telegram_file_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','published','failed')),
  published_message_id INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS agent_draft_status ON agent_drafts(status, created_at DESC);

CREATE TABLE IF NOT EXISTS agent_publications (
  draft_id TEXT PRIMARY KEY,
  update_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'requested' CHECK(status IN ('requested','published','failed')),
  channel_message_id INTEGER,
  requested_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- User-submitted moments. Pending objects stay under a private prefix; only
-- approved moments are copied to moments/public/. No raw IP or device value
-- is stored, only their SHA-256 hashes.
CREATE TABLE IF NOT EXISTS moments (
  id TEXT PRIMARY KEY,
  manage_token TEXT NOT NULL UNIQUE,
  object_key_pending TEXT,
  object_key_public TEXT,
  caption TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','deleted')),
  ip_hash TEXT NOT NULL,
  device_hash TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  delete_after TEXT
);
CREATE INDEX IF NOT EXISTS moments_status_created
  ON moments(status, created_at DESC);
CREATE INDEX IF NOT EXISTS moments_created
  ON moments(created_at);
CREATE INDEX IF NOT EXISTS moments_delete_after
  ON moments(status, delete_after);
CREATE INDEX IF NOT EXISTS moments_ip_hash_created
  ON moments(ip_hash, created_at);
CREATE INDEX IF NOT EXISTS moments_device_hash_created
  ON moments(device_hash, created_at);
