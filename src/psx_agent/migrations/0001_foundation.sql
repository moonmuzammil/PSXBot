-- Phase 2: foundation, sources, market data, Shariah eligibility.
-- Money/prices are INTEGER paisa. Timestamps are UTC ISO-8601 text. Dates are YYYY-MM-DD (PKT session date).

CREATE TABLE app_state (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE policy_versions (
  version TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('risk','fees','settings','strategy')),
  content_json TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (kind, content_hash)
);

CREATE TABLE mode_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_mode TEXT,
  to_mode TEXT NOT NULL,
  reason TEXT NOT NULL,
  actor TEXT NOT NULL,
  at TEXT NOT NULL
);

CREATE TABLE sources (
  source_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  entitlement_note TEXT,
  allowed_uses TEXT,
  is_synthetic INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK (enabled = 0 OR (entitlement_note IS NOT NULL AND length(trim(entitlement_note)) > 0))
);

CREATE TABLE source_events (
  event_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sources(source_id),
  kind TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  original_name TEXT,
  raw_path TEXT,
  received_at TEXT NOT NULL,
  published_at TEXT,
  meta_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE (source_id, content_hash)
);

CREATE TABLE data_quality_issues (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT REFERENCES source_events(event_id),
  severity TEXT NOT NULL CHECK (severity IN ('INFO','WARN','ERROR')),
  code TEXT NOT NULL,
  symbol TEXT,
  row_ref TEXT,
  detail TEXT NOT NULL,
  at TEXT NOT NULL
);

CREATE TABLE instruments (
  symbol TEXT PRIMARY KEY,
  name TEXT,
  sector TEXT,
  kind TEXT NOT NULL DEFAULT 'EQUITY' CHECK (kind IN ('EQUITY','INDEX','ETF','OTHER')),
  lot_size INTEGER NOT NULL DEFAULT 1 CHECK (lot_size > 0),
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','SUSPENDED','DELISTED','UNKNOWN')),
  is_synthetic INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);

CREATE TABLE market_bars (
  symbol TEXT NOT NULL REFERENCES instruments(symbol),
  session_date TEXT NOT NULL,
  open INTEGER NOT NULL CHECK (open > 0),
  high INTEGER NOT NULL CHECK (high > 0),
  low INTEGER NOT NULL CHECK (low > 0),
  close INTEGER NOT NULL CHECK (close > 0),
  volume INTEGER NOT NULL CHECK (volume >= 0),
  event_id TEXT REFERENCES source_events(event_id),
  ingested_at TEXT NOT NULL,
  PRIMARY KEY (symbol, session_date),
  CHECK (high >= low AND high >= open AND high >= close AND low <= open AND low <= close)
);
CREATE INDEX ix_bars_date ON market_bars(session_date);

CREATE TABLE bar_revisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  session_date TEXT NOT NULL,
  old_json TEXT NOT NULL,
  new_json TEXT NOT NULL,
  event_id TEXT,
  at TEXT NOT NULL
);

CREATE TABLE market_calendars (
  version TEXT PRIMARY KEY,
  effective_from TEXT NOT NULL,
  valid_until TEXT NOT NULL,
  verified INTEGER NOT NULL DEFAULT 0,
  content_json TEXT NOT NULL,
  loaded_at TEXT NOT NULL
);

CREATE TABLE corporate_actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL REFERENCES instruments(symbol),
  ex_date TEXT NOT NULL,
  action_type TEXT NOT NULL CHECK (action_type IN ('BONUS','SPLIT','DIVIDEND','RIGHT')),
  ratio TEXT,              -- decimal text: bonus 0.10 = 10%; split 2 = 2-for-1; right 0.2 = 20%
  amount INTEGER,          -- dividend per share, paisa
  subscription_price INTEGER, -- rights price, paisa
  announced_date TEXT,
  event_id TEXT REFERENCES source_events(event_id),
  recorded_at TEXT NOT NULL,
  UNIQUE (symbol, ex_date, action_type)
);

CREATE TABLE eligibility_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('COMPLIANT','NON_COMPLIANT')),
  effective_from TEXT NOT NULL,
  effective_to TEXT,
  list_name TEXT NOT NULL,
  evidence TEXT NOT NULL,
  event_id TEXT REFERENCES source_events(event_id),
  recorded_at TEXT NOT NULL,
  UNIQUE (symbol, effective_from, list_name, status)
);
CREATE INDEX ix_elig_symbol ON eligibility_history(symbol, effective_from);
