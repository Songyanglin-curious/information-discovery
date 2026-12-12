-- 招聘业务库结构；与旧 data/discovery.sqlite3、platform-data 的状态目录都独立。
-- 版本：1。修改结构时同步提升 user_version 并补充迁移说明。

PRAGMA user_version = 1;

CREATE TABLE job (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    source_job_id TEXT NOT NULL,
    title TEXT,
    company_name TEXT,
    location_text TEXT,
    city_text TEXT,
    job_url TEXT,
    jd_text TEXT,
    salary TEXT,
    experience TEXT,
    education TEXT,
    mapping_version TEXT NOT NULL,
    current_observed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (source, source_job_id)
);

CREATE INDEX job_by_source ON job (source, current_observed_at);

CREATE TABLE job_observation (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES job (id) ON DELETE RESTRICT,
    source TEXT NOT NULL,
    source_job_id TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    evidence_id TEXT,
    record_index INTEGER NOT NULL,
    observed_at TEXT,
    mapping_version TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    diagnostics_json TEXT,
    imported_at TEXT NOT NULL,
    UNIQUE (source, execution_id, record_index)
);

CREATE INDEX observation_by_job ON job_observation (job_id, observed_at);
CREATE INDEX observation_by_execution ON job_observation (source, execution_id);

CREATE TABLE job_import (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    execution_status TEXT,
    sample_status TEXT,
    mapping_version TEXT NOT NULL,
    requested_scope_json TEXT,
    effective_scope_json TEXT,
    observed_scope_json TEXT,
    counts_json TEXT,
    mapping_issues_json TEXT,
    imported_at TEXT NOT NULL,
    UNIQUE (source, execution_id)
);

CREATE INDEX import_by_source ON job_import (source, imported_at);
