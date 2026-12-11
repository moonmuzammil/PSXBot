-- Phase 4: research and decisions.
CREATE TABLE financial_facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  period_end TEXT NOT NULL,
  metric TEXT NOT NULL,
  value TEXT NOT NULL,      -- decimal text
  unit TEXT NOT NULL DEFAULT 'PKR',
  published_date TEXT NOT NULL,
  event_id TEXT REFERENCES source_events(event_id),
  recorded_at TEXT NOT NULL,
  UNIQUE (symbol, period_end, metric, published_date)
);

CREATE TABLE research_notes (
  note_id TEXT PRIMARY KEY,
  symbol TEXT,
  as_of TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '[]',
  author TEXT NOT NULL DEFAULT 'rules',
  created_at TEXT NOT NULL
);

CREATE TABLE strategy_versions (
  strategy_id TEXT NOT NULL,
  version TEXT NOT NULL,
  params_json TEXT NOT NULL,
  params_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ACTIVE_PAPER','CHALLENGER','PROPOSED','RETIRED')),
  created_at TEXT NOT NULL,
  approved_by TEXT,
  PRIMARY KEY (strategy_id, version)
);

CREATE TABLE decisions (
  decision_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  namespace TEXT NOT NULL,   -- PAPER | MANUAL | RESEARCH | BT:<run>
  as_of_date TEXT NOT NULL,
  created_at TEXT NOT NULL,
  symbol TEXT,
  mode TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('BUY_CANDIDATE','HOLD','EXIT_CANDIDATE','NO_TRADE')),
  strategy_id TEXT NOT NULL,
  strategy_version TEXT NOT NULL,
  bucket TEXT,
  horizon_sessions INTEGER,
  entry_low INTEGER,
  entry_high INTEGER,
  stop INTEGER,
  target INTEGER,
  score INTEGER,             -- heuristic rank score x1000, NOT a probability
  thesis TEXT NOT NULL,
  counter_evidence_json TEXT NOT NULL DEFAULT '[]',
  missing_data_json TEXT NOT NULL DEFAULT '[]',
  shariah_status TEXT NOT NULL,
  data_quality_status TEXT NOT NULL,
  guard_result TEXT NOT NULL DEFAULT 'NOT_CHECKED',
  reason_codes_json TEXT NOT NULL DEFAULT '[]',
  sizing_json TEXT NOT NULL DEFAULT '{}',
  input_snapshot_json TEXT NOT NULL DEFAULT '{}',
  signal_id TEXT,
  order_id TEXT
);
CREATE INDEX ix_decisions_ns_date ON decisions(namespace, as_of_date);
CREATE INDEX ix_decisions_symbol ON decisions(symbol, as_of_date);

CREATE TABLE decision_evidence (
  decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
  evidence_type TEXT NOT NULL,
  evidence_ref TEXT NOT NULL,
  detail TEXT,
  PRIMARY KEY (decision_id, evidence_type, evidence_ref)
);
