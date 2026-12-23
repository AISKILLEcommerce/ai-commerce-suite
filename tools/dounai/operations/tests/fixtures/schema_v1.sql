CREATE TABLE schema_version(version INTEGER PRIMARY KEY);
CREATE TABLE settings(id INTEGER PRIMARY KEY, content TEXT NOT NULL);
CREATE TABLE accounts(account_id TEXT PRIMARY KEY, content TEXT NOT NULL,
              login_status TEXT NOT NULL DEFAULT 'unknown', abnormal_status TEXT NOT NULL DEFAULT '', last_published REAL);
CREATE TABLE source_metadata(source_task_id TEXT PRIMARY KEY, content TEXT NOT NULL);
CREATE TABLE discoveries(source_task_id TEXT PRIMARY KEY, status TEXT NOT NULL,
              reason TEXT NOT NULL, content TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE publish_tasks(
              publish_task_id TEXT PRIMARY KEY,source_task_id TEXT NOT NULL UNIQUE,product_id TEXT NOT NULL,
              product_title TEXT NOT NULL,video_path TEXT NOT NULL,video_sha256 TEXT NOT NULL UNIQUE,
              caption TEXT NOT NULL,hashtags TEXT NOT NULL,target_market TEXT NOT NULL,
              account_id TEXT NOT NULL,browser_profile_id TEXT NOT NULL,scheduled_at REAL,
              publish_status TEXT NOT NULL,retry_count INTEGER NOT NULL DEFAULT 0,published_at REAL,
              published_video_url TEXT,error_code TEXT,error_message TEXT,screenshot_path TEXT,
              created_at REAL NOT NULL,updated_at REAL NOT NULL,heartbeat REAL,next_at REAL NOT NULL DEFAULT 0,
              side_effect_started INTEGER NOT NULL DEFAULT 0,publish_id TEXT,options TEXT NOT NULL,
              test_passed INTEGER NOT NULL DEFAULT 0,mode TEXT NOT NULL,reviewed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE logs(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL NOT NULL,
              publish_task_id TEXT,kind TEXT NOT NULL,content TEXT NOT NULL);
CREATE TABLE worker(id INTEGER PRIMARY KEY,heartbeat REAL,started_at REAL,error TEXT);
CREATE TABLE resources(id INTEGER PRIMARY KEY AUTOINCREMENT,at REAL,cpu_percent REAL,
              memory_bytes INTEGER,active_count INTEGER);