CREATE TABLE discovery_run (
    id TEXT PRIMARY KEY,
    task_json TEXT NOT NULL,
    search_key TEXT NOT NULL,
    started_at REAL NOT NULL,
    completed_at REAL,
    mode TEXT NOT NULL CHECK (mode IN ('live', 'reuse', 'replay')),
    search_json TEXT,
    result_json TEXT
);
CREATE INDEX reusable_runs ON discovery_run (search_key, completed_at DESC);
CREATE TABLE job_record (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    latest_json TEXT,
    latest_run_id TEXT REFERENCES discovery_run(id),
    UNIQUE (source, url)
);
CREATE TABLE job_observation (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES discovery_run(id),
    job_id INTEGER REFERENCES job_record(id),
    source TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('search', 'detail')),
    observed_at REAL NOT NULL,
    raw_json TEXT NOT NULL,
    disposition TEXT NOT NULL,
    normalized_json TEXT
);
CREATE INDEX observations_by_run ON job_observation (run_id);
CREATE TABLE tool_call (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES discovery_run(id),
    kind TEXT NOT NULL CHECK (kind IN ('search', 'detail')),
    source TEXT,
    started_at REAL NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'started'
);
CREATE INDEX calls_by_kind ON tool_call (kind, started_at);
CREATE TABLE source_event (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    run_id TEXT REFERENCES discovery_run(id),
    at REAL NOT NULL,
    blocked INTEGER NOT NULL CHECK (blocked IN (0, 1)),
    reason TEXT NOT NULL
);
PRAGMA user_version = 1;
