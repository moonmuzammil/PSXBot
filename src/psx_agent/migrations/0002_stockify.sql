-- Phase 3: Stockify inbox. Raw text is untrusted data.
CREATE TABLE stockify_messages (
  msg_id TEXT PRIMARY KEY,
  event_id TEXT REFERENCES source_events(event_id),
  content_hash TEXT NOT NULL UNIQUE,
  channel TEXT NOT NULL CHECK (channel IN ('GROUP','NEWS_CHANNEL','OTHER')),
  sender TEXT,
  posted_at TEXT,
  received_at TEXT NOT NULL,
  raw_text TEXT NOT NULL,
  classified_as TEXT NOT NULL CHECK (classified_as IN ('CALL','CALL_UPDATE','NEWS','OTHER')),
  parse_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE signals (
  signal_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL REFERENCES sources(source_id),
  symbol TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('LONG','SHORT')),
  state TEXT NOT NULL,
  current_rev INTEGER NOT NULL,
  confirmed INTEGER NOT NULL DEFAULT 0,
  first_msg_id TEXT NOT NULL REFERENCES stockify_messages(msg_id),
  published_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_signals_symbol ON signals(symbol, state);

CREATE TABLE signal_revisions (
  rev_id TEXT PRIMARY KEY,
  signal_id TEXT NOT NULL REFERENCES signals(signal_id),
  rev_no INTEGER NOT NULL,
  msg_id TEXT REFERENCES stockify_messages(msg_id),
  change_kind TEXT NOT NULL,
  state TEXT NOT NULL,
  entry_low INTEGER,
  entry_high INTEGER,
  targets_json TEXT NOT NULL DEFAULT '[]',
  stop INTEGER,
  horizon_sessions INTEGER,
  expiry_date TEXT,
  field_confidence_json TEXT NOT NULL DEFAULT '{}',
  extraction_confidence INTEGER NOT NULL DEFAULT 0, -- 0..100
  edited_by_owner INTEGER NOT NULL DEFAULT 0,
  notes TEXT,
  recorded_at TEXT NOT NULL,
  UNIQUE (signal_id, rev_no)
);

CREATE TABLE news_items (
  news_id TEXT PRIMARY KEY,
  msg_id TEXT REFERENCES stockify_messages(msg_id),
  headline TEXT NOT NULL,
  symbols_json TEXT NOT NULL DEFAULT '[]',
  sectors_json TEXT NOT NULL DEFAULT '[]',
  category TEXT NOT NULL,
  materiality TEXT NOT NULL CHECK (materiality IN ('LOW','MEDIUM','HIGH')),
  sentiment INTEGER NOT NULL DEFAULT 0 CHECK (sentiment BETWEEN -2 AND 2),
  verified INTEGER NOT NULL DEFAULT 0,
  is_rumour INTEGER NOT NULL DEFAULT 0,
  published_at TEXT,
  recorded_at TEXT NOT NULL
);
