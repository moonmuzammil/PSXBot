-- Phase 6: outcomes, lessons, experiments, searchable memory.
CREATE TABLE outcomes (
  outcome_id TEXT PRIMARY KEY,
  decision_id TEXT NOT NULL UNIQUE REFERENCES decisions(decision_id),
  status TEXT NOT NULL CHECK (status IN ('PENDING','WIN','LOSS','FLAT','NOT_TRIGGERED','AMBIGUOUS','NO_DATA')),
  exit_reason TEXT,
  entry_price INTEGER,
  exit_price INTEGER,
  sessions_held INTEGER,
  gross_return_bps INTEGER,
  net_return_bps INTEGER,
  r_multiple_x100 INTEGER,
  mfe_bps INTEGER,
  mae_bps INTEGER,
  detail_json TEXT NOT NULL DEFAULT '{}',
  labelled_at TEXT NOT NULL,
  horizon_end TEXT
);

CREATE TABLE lessons (
  lesson_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  category TEXT NOT NULL,
  scope TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  sample_size INTEGER NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE experiments (
  exp_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  strategy_id TEXT NOT NULL,
  base_version TEXT NOT NULL,
  proposed_params_json TEXT NOT NULL,
  rationale TEXT NOT NULL,
  expected_tradeoffs TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PROPOSED','VALIDATED_PASS','VALIDATED_FAIL','REJECTED','APPROVED_PAPER')),
  result_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT
);

CREATE VIRTUAL TABLE memory_fts USING fts5(
  kind, ref_id UNINDEXED, symbol, as_of UNINDEXED, title, body, tokenize = 'porter unicode61'
);
