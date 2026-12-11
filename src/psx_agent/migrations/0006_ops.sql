-- Phase 7: scheduler, incidents, reports, backtests.
CREATE TABLE job_runs (
  job_key TEXT PRIMARY KEY,   -- job_name:period, idempotent
  job_name TEXT NOT NULL,
  period TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('RUNNING','OK','FAILED','MISSED')),
  started_at TEXT,
  finished_at TEXT,
  detail TEXT
);

CREATE TABLE heartbeats (
  name TEXT PRIMARY KEY,
  at TEXT NOT NULL,
  detail TEXT
);

CREATE TABLE incidents (
  incident_id TEXT PRIMARY KEY,
  severity TEXT NOT NULL CHECK (severity IN ('INFO','WARN','CRITICAL')),
  kind TEXT NOT NULL,
  detail TEXT NOT NULL,
  at TEXT NOT NULL,
  resolved_at TEXT,
  resolution TEXT
);

CREATE TABLE report_runs (
  report_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  period TEXT NOT NULL,
  path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (kind, period, path)
);

CREATE TABLE backtest_runs (
  run_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  split TEXT NOT NULL CHECK (split IN ('FULL','TRAIN','VALIDATION','HOLDOUT','WALK_FORWARD','STRESS')),
  config_json TEXT NOT NULL,
  data_hash TEXT NOT NULL,
  result_json TEXT NOT NULL,
  result_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE holdout_access (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  purpose TEXT NOT NULL,
  config_hash TEXT NOT NULL UNIQUE,
  run_id TEXT,
  at TEXT NOT NULL
);
