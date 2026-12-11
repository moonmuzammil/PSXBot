-- Phase 5: portfolio, orders, fills, guard and halts. Paper and manual namespaces are isolated.
CREATE TABLE portfolios (
  portfolio_id TEXT PRIMARY KEY,
  namespace TEXT NOT NULL UNIQUE,
  initial_cash INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  start_date TEXT NOT NULL
);

CREATE TABLE cash_ledger (
  entry_id TEXT PRIMARY KEY,
  portfolio_id TEXT NOT NULL REFERENCES portfolios(portfolio_id),
  session_date TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('DEPOSIT','WITHDRAWAL','BUY','SELL','FEE','DIVIDEND','ADJUST')),
  amount INTEGER NOT NULL,
  settles_on TEXT NOT NULL,
  ref_id TEXT,
  note TEXT,
  at TEXT NOT NULL
);
CREATE INDEX ix_ledger_pf ON cash_ledger(portfolio_id, session_date);

CREATE TABLE orders (
  order_id TEXT PRIMARY KEY,
  client_corr_id TEXT NOT NULL UNIQUE,
  portfolio_id TEXT NOT NULL REFERENCES portfolios(portfolio_id),
  decision_id TEXT,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
  qty INTEGER NOT NULL CHECK (qty > 0),
  filled_qty INTEGER NOT NULL DEFAULT 0,
  order_type TEXT NOT NULL DEFAULT 'LIMIT' CHECK (order_type IN ('LIMIT')),
  limit_price INTEGER NOT NULL CHECK (limit_price > 0),
  state TEXT NOT NULL,
  created_session TEXT NOT NULL,
  valid_until TEXT NOT NULL,
  reserved_cash INTEGER NOT NULL DEFAULT 0,
  plan_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_orders_pf_state ON orders(portfolio_id, state);

CREATE TABLE order_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id TEXT NOT NULL REFERENCES orders(order_id),
  from_state TEXT,
  to_state TEXT NOT NULL,
  note TEXT,
  at TEXT NOT NULL
);

CREATE TABLE fills (
  fill_id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL REFERENCES orders(order_id),
  portfolio_id TEXT NOT NULL REFERENCES portfolios(portfolio_id),
  symbol TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
  qty INTEGER NOT NULL CHECK (qty > 0),
  price INTEGER NOT NULL CHECK (price > 0),
  fees INTEGER NOT NULL CHECK (fees >= 0),
  fee_detail_json TEXT NOT NULL,
  session_date TEXT NOT NULL,
  settles_on TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('PAPER_SIM','MANUAL_IMPORT','BACKTEST_SIM')),
  at TEXT NOT NULL
);
CREATE INDEX ix_fills_pf ON fills(portfolio_id, symbol);

CREATE TABLE position_plans (
  portfolio_id TEXT NOT NULL REFERENCES portfolios(portfolio_id),
  symbol TEXT NOT NULL,
  bucket TEXT NOT NULL,
  stop INTEGER NOT NULL,
  target INTEGER NOT NULL,
  exit_by TEXT,
  decision_id TEXT,
  strategy_id TEXT,
  opened_on TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (portfolio_id, symbol)
);

CREATE TABLE guard_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  portfolio_id TEXT,
  decision_id TEXT,
  order_id TEXT,
  action TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('APPROVED','REJECTED')),
  reason_codes_json TEXT NOT NULL,
  checks_json TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  session_date TEXT,
  at TEXT NOT NULL
);

CREATE TABLE halt_events (
  halt_id TEXT PRIMARY KEY,
  portfolio_id TEXT,         -- NULL = global kill switch
  kind TEXT NOT NULL CHECK (kind IN ('DAILY_LOSS','WEEKLY_LOSS','DRAWDOWN','KILL_SWITCH','INCIDENT')),
  reason TEXT NOT NULL,
  session_date TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  at TEXT NOT NULL,
  cleared_at TEXT,
  cleared_by TEXT,
  clear_note TEXT
);

CREATE TABLE equity_snapshots (
  portfolio_id TEXT NOT NULL REFERENCES portfolios(portfolio_id),
  session_date TEXT NOT NULL,
  cash INTEGER NOT NULL,
  settled_cash INTEGER NOT NULL,
  reserved_cash INTEGER NOT NULL,
  market_value INTEGER NOT NULL,
  equity INTEGER NOT NULL,
  hwm INTEGER NOT NULL,
  realized_pnl INTEGER NOT NULL,
  unrealized_pnl INTEGER NOT NULL,
  fees_total INTEGER NOT NULL,
  stale_marks INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL,
  PRIMARY KEY (portfolio_id, session_date)
);

CREATE TABLE reconciliations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  portfolio_id TEXT NOT NULL,
  session_date TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('OK','MISMATCH')),
  detail_json TEXT NOT NULL,
  at TEXT NOT NULL
);
