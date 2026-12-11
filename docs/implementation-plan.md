# PSX Trading Agent — Implementation Plan (MVP, paper mode)

**Version:** 0.1 · 11 Dec 2026 · **Status:** Draft for owner review
**Source of truth:** `docs/PSX_TRADING_AGENT_PRODUCT_SPEC.md` (the "spec"). Section numbers below (§) refer to it.
**Scope of this plan:** Spec Phases 1–7 (everything that works without broker API access or new accounts). Phases 8–10 (forward paper validation, broker integration, live pilot) are listed only as gates.

Live trading is **out of scope** and will be physically absent from the code: there is no live order transport module, no credential store wired to an adapter, and `LIVE_*` modes refuse to activate.

---

## 0. How to read this plan

- **Modules** (Part A) are the code areas from spec §5.2 and what each one owns.
- **Phases** (Part B) are the order of delivery. Each phase ends with a demo-able vertical slice and a review checkpoint.
- **Tasks** carry IDs like `P2-T3`. Each lists files, dependencies, acceptance tests and a size (S ≈ <½ day, M ≈ ½–1 day, L ≈ 1–2 days of AI-assisted work).
- Part C lists facts, proposed defaults and open decisions, kept separate as §17.1 requires.

---

## Part A — Modules

| # | Module (`src/psx_agent/…`) | Owns | Key tables | Built in |
|---|---|---|---|---|
| M1 | `core` | Config loading, typed settings, operating mode, money type (integer paisa), clock/timezone, IDs, logging with redaction, process lock | `policy_versions`, `mode_events` | P2 |
| M2 | `memory/db` | SQLite connection (WAL, FKs), migrations, schema version, transactions, backup/restore, FTS5 search | `schema_version`, `*_fts` | P2, P6 |
| M3 | `ingestion` | Source registry with entitlement notes, file adapters (CSV/XLSX/TXT), content hashing, dedup, immutable raw events, data-quality checks | `sources`, `source_events`, `data_quality_issues` | P2, P3 |
| M4 | `market` | Instruments, sectors, daily bars, trading calendar and sessions, corporate actions, liquidity/universe filter | `instruments`, `market_bars`, `market_sessions`, `corporate_actions` | P2 |
| M5 | `shariah` | Effective-dated eligibility history, list imports, mechanism policy (long-only, cash, no intraday), purification records | `eligibility_history`, `purification_records` | P2, P5 |
| M6 | `ingestion/stockify` | Manual paste/file import of calls and news, parser, revision tracking, call lifecycle, source scoring | `signals`, `signal_revisions`, `news_items` | P3, P6 |
| M7 | `research` | Indicator functions (SMA, EMA, RSI, MACD, ATR, rel. volume, S/R, breakouts), regime detection, fundamentals facts, evidence-linked research notes, optional local-LLM summarizer behind an interface | `research_notes`, `financial_facts`, `macro_events` | P4 |
| M8 | `strategies` | Versioned strategies (trend pullback, breakout, medium-term trend+fundamental, Stockify-call evaluator, no-trade baseline), scoring, decision records | `strategy_versions`, `decisions`, `decision_evidence` | P4 |
| M9 | `risk` | Fee/cost model, position sizing (§7.3), exposure caps, loss halts, the independent hard guard (§11.3) | `guard_events`, `halt_events` | P5 |
| M10 | `execution` | Adapter interface with capability flags; `PaperBroker`; `ManualTicket` workflow; order state machine (§11.2). **No live adapter.** | `order_intents`, `orders`, `fills` | P5 |
| M11 | `portfolio` | Cash ledger, reservations, positions, settlement (T+2 assumption, configurable), mark-to-market, equity/drawdown baselines, reconciliation | `portfolios`, `cash_ledger`, `positions`, `reservations`, `reconciliations` | P5 |
| M12 | `learning` | Outcome labelling at horizon, metrics, source/strategy comparison, lessons, experiment proposals, champion/challenger in paper | `outcomes`, `metrics`, `lessons`, `experiments` | P6 |
| M13 | `backtest` | Event-driven daily-bar simulator reusing strategies, guard, fee model and paper fills; point-in-time data access; walk-forward splits | `backtest_runs`, `backtest_trades` | P7 |
| M14 | `scheduler` | Job registry, idempotent job keys, missed-run handling, heartbeat, single-instance lock, `launchd` plist template (not installed automatically) | `job_runs`, `checkpoints`, `incidents` | P7 |
| M15 | `reports` | Daily/weekly report builder (Markdown + CSV) per §13 | `report_runs` | P7 |
| M16 | `ui` | Streamlit dashboard on `127.0.0.1`: Overview, Stockify inbox, Research, Opportunities, Portfolio, Backtests, Memory & journal, Learning lab, Reports, Settings, Safety | — | P7 (screens added as features land) |
| M17 | `cli` | `psx-agent` command: `init`, `import`, `research`, `decide`, `paper-run`, `backtest`, `report`, `backup`, `restore`, `halt`, `status`, `ui` | — | grows every phase |

**Dependency direction (enforced by tests):** `ui`/`cli` → `scheduler`/`reports` → `learning`/`backtest` → `strategies` → `research` → `market`/`shariah`/`ingestion` → `memory`/`core`. `risk` depends only on `core`, `market`, `shariah`, `portfolio` read models. `execution` never imports `research` or any LLM code.

---

## Part B — Phases and tasks

### Phase 1 — Discovery and planning (this document)

| ID | Task | Output | Size | Status |
|---|---|---|---|---|
| P1-T1 | Read spec, inspect project folder | Folder held only the spec | S | Done |
| P1-T2 | Inspect Mac | Apple Silicon (arm64), macOS, `~/.ollama` exists (Ollama likely installed). Python version, RAM and disk still to check when a project folder is connected | S | Partly done |
| P1-T3 | Write implementation plan | `docs/implementation-plan.md` | M | Done |
| P1-T4 | Record decisions, blockers, proposed defaults | `docs/decisions.md` | S | Done |
| P1-T5 | Data-source register | `docs/data-sources.md` | S | With P2 |

**Gate:** owner reviews this plan and the open decisions in `docs/decisions.md`.

---

### Phase 2 — Local foundation and data (≈2–4 days)

Goal: `psx-agent init` creates a local database; owner-provided (or fixture) price, calendar and Shariah files import with provenance and data-quality checks.

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P2-T1 | Repo skeleton: `pyproject.toml` (Python ≥3.11, pinned deps), Ruff, pytest, `.gitignore`, `README.md`, `AGENTS.md`, `.env.example` | root files | — | `pytest` runs; `ruff check` clean | S |
| P2-T2 | `core`: settings from `config/*.toml`, `Mode` enum (default `PAPER`), `Money` in integer paisa, PKT/UTC clock, redacting logger, process lock | `core/*.py`, `config/default.toml`, `config/risk_policy.toml` | T1 | Money never uses float; `LIVE_*` mode load raises; second process lock fails | M |
| P2-T3 | `memory/db`: SQLite (WAL, FKs), numbered SQL migrations, schema version | `memory/db.py`, `migrations/0001_*.sql` | T2 | Fresh init; re-run is no-op; FK violation rejected | M |
| P2-T4 | `ingestion` base: source registry with entitlement fields, raw event store with SHA-256 dedup, data-quality issue log | `ingestion/sources.py`, `ingestion/raw.py` | T3 | Same file twice → one event; source without entitlement note can't be enabled | M |
| P2-T5 | `market`: instruments and sectors, daily OHLCV import from CSV (PSX historical download format + generic), validation (high≥low, non-negative volume, gaps, duplicates, stale) | `market/instruments.py`, `market/bars.py`, `ingestion/adapters/csv_bars.py` | T4 | Bad rows logged not imported; freshness indicator computed | M |
| P2-T6 | Trading calendar: owner-editable holiday/session file with version + effective date; Friday split session; Ramadan override | `market/calendar.py`, `config/calendar_2026.toml` | T3 | Holiday/Friday recess → session closed; stale calendar → "unknown", blocks orders | S |
| P2-T7 | Corporate actions import (bonus, split, dividend, rights) and adjusted-price series for features only | `market/corporate_actions.py` | T5 | Adjusted series correct on fixture; raw prices untouched | M |
| P2-T8 | `shariah`: eligibility list import with effective dates and evidence ref; point-in-time lookup | `shariah/eligibility.py` | T4 | Unknown/conflicting → `UNKNOWN`; lookup respects dates | S |
| P2-T9 | Fixtures: clearly labelled **synthetic** data (`FIXTURE_` tickers) for tests; never shown as real | `tests/fixtures/*` | T5–T8 | UI/report label fixture data as synthetic | S |
| P2-T10 | CLI: `init`, `import bars|calendar|shariah|actions`, `status` | `cli.py` | all | End-to-end import of fixtures on clean machine | S |

**Phase gate:** repeatable setup, provenance stored, quality failures tested.

---

### Phase 3 — Stockify inbox (≈2–3 days)

Goal: owner pastes a WhatsApp message or drops an exported chat `.txt`; calls and news are parsed, shown for confirmation, and tracked through revisions.

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P3-T1 | Raw message store (paste, `.txt` chat export, CSV) with message hash; inbox folder `local_data/inbox/` | `ingestion/stockify/importer.py` | P2-T4 | Duplicate paste → one event; raw text preserved | S |
| P3-T2 | Deterministic parser: ticker(s), side, entry range, targets, stop, horizon, expiry; extraction confidence per field; unknown fields stay `null` | `ingestion/stockify/parser.py` | T1 | Golden tests on ~30 sample formats; ambiguous ticker flagged; never invents a price | L |
| P3-T3 | Call lifecycle and revisions: NEW → ACTIVE → TARGET_HIT / STOPPED / EXPIRED / CANCELLED / INVALIDATED; edits as new revisions | `ingestion/stockify/lifecycle.py` | T2 | Edited/cancelled call keeps history; one logical signal | M |
| P3-T4 | Safety: short calls stored as bearish research only; message text treated as untrusted (no instruction execution, escaped in UI) | `ingestion/stockify/policy.py` | T2 | Short call never produces BUY or SELL-short intent; injection text inert | S |
| P3-T5 | News items: tickers/sectors, category, materiality, sentiment (rule-based), "unverified" flag for rumours | `ingestion/stockify/news.py` | T1 | Rumour stays unverified | M |
| P3-T6 | Owner confirmation flow (CLI now, UI in P7): accept/edit uncertain fields | `cli.py` | T2 | Unconfirmed calls can't become trade candidates | S |

**Open input:** a few real (anonymised if preferred) Stockify call and news messages to tune the parser. Until then, parser is built against synthetic examples in the formats the spec lists.

---

### Phase 4 — Research and strategy (≈3–4 days)

Goal: for each eligible, liquid instrument, compute features and produce ranked candidates or explicit no-trade decisions with evidence.

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P4-T1 | Indicators (pure functions, pandas): SMA, EMA, RSI, MACD, ATR, relative volume, 20/55-day highs/lows, simple S/R | `research/indicators.py` | P2-T5 | Match hand-calculated values on fixtures | M |
| P4-T2 | Point-in-time data access layer (`as_of` everywhere) | `research/pit.py` | P2 | Lookahead test: future bar never visible | S |
| P4-T3 | Universe: Shariah-eligible, not suspended, liquidity floor, fresh data | `market/universe.py` | P2-T8, T2 | Unknown Shariah excluded | S |
| P4-T4 | Market regime from index/breadth (KMI-30 if owner provides series; else breadth of universe) | `research/regime.py` | T1 | Regime label deterministic on fixture | S |
| P4-T5 | Fundamentals facts import (owner CSV: EPS, revenue, debt, dividends, with period + publish date) | `research/fundamentals.py` | P2-T4 | Fact unavailable before publish date | M |
| P4-T6 | Strategies v1: `swing-pullback-v1`, `swing-breakout-v1`, `medium-trend-fund-v1`, `stockify-eval-v1`, `no-trade-baseline` — parameters in versioned TOML | `strategies/*.py`, `config/strategies/*.toml` | T1–T5 | Each yields entry/stop/target or NO_TRADE with reason codes | L |
| P4-T7 | Decision record (§6.3) with evidence IDs, counter-evidence, missing data; persisted before any outcome | `strategies/decisions.py` | T6 | Missing input → NO_TRADE `MISSING_VERIFIED_DATA` | M |
| P4-T8 | Optional local LLM (Ollama) for research summaries only, behind `Summarizer` interface with deterministic fallback; never sees order code | `research/llm.py` | T7 | LLM off/unavailable → same decisions | S |
| P4-T9 | CLI `research`, `decide --as-of` | `cli.py` | T7 | Same inputs → identical decisions | S |

---

### Phase 5 — Risk, Shariah guard and paper execution (≈3–4 days)

Goal: every candidate passes through a deterministic guard; approved ones become paper orders with realistic fills and costs, or manual tickets.

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P5-T1 | Fee model: commission (rate + minimum), CDC, SECP/PSX levies, CVT/sales tax on commission, slippage — all from `config/fees.toml`, flagged **UNVERIFIED** until MMK schedule supplied | `risk/fees.py` | P2-T2 | Round-trip cost matches hand calc; unverified schedule shown in every report | M |
| P5-T2 | Position sizing per §7.3 (largest whole-lot qty meeting all constraints; never rounds up) | `risk/sizing.py` | T1 | §7.3 worked example; fee-pushes-over-limit → smaller qty or none | M |
| P5-T3 | Portfolio ledger: cash ledger, reservations, positions, settlement (T+2 configurable), MTM, equity HWM, daily/weekly baselines | `portfolio/*.py` | P2-T3 | State reproducible from ledger replay | L |
| P5-T4 | Hard guard (§11.3) with reason codes: mode, session, data freshness, Shariah status + mechanism, possession for sells, caps, cash reserve, R:R, aggregate open risk, halts, averaging-down ban | `risk/guard.py` | T2, T3, P2-T6, P2-T8 | Every §16 risk/Shariah scenario has a test | L |
| P5-T5 | Halts: daily/weekly/drawdown halts persisted; reset needs explicit owner command with audit | `risk/halts.py` | T4 | Halt survives restart; only risk-reducing actions allowed | S |
| P5-T6 | Execution interface with capability flags; order state machine incl. `UNKNOWN` | `execution/base.py`, `execution/states.py` | P2 | Illegal transitions rejected | M |
| P5-T7 | `PaperBroker`: limit orders filled next session on daily bars, conservative (gap handling; stop-before-target if both touched); partial-fill option; isolated paper namespace | `execution/paper.py` | T6, T3 | No same-bar fill after seeing close; paper IDs prefixed `PAPER-` | M |
| P5-T8 | `ManualTicket`: printable ticket for Trade-Flair; owner imports actual fill | `execution/manual.py` | T6 | Fill import reconciles cash/position | S |
| P5-T9 | Live lockout: no live adapter module; `LIVE_*` modes raise; test asserts no network/broker transport is importable | `execution/__init__.py`, `tests/test_live_lockout.py` | T6 | §16 "Live test configuration absent" passes | S |
| P5-T10 | Kill switch: `psx-agent halt` persists immediately | `cli.py` | T5 | Blocks new risk; reports open positions | S |

---

### Phase 6 — Persistent memory and learning (≈3–4 days)

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P6-T1 | FTS5 search over research notes, decisions, lessons, Stockify messages; filters by ticker/date/strategy/source/reason | `memory/search.py` | P4 | Search returns provenance | M |
| P6-T2 | Pinned policy memory + context packet builder (policy, state, recent facts, analogous decisions, lessons, data ages) | `memory/context.py` | T1 | Policy always included; missing stays missing | M |
| P6-T3 | Outcome labelling at horizon/exit; append-only; unresolved stay pending | `learning/outcomes.py` | P5 | Re-run is idempotent; historic records unchanged | M |
| P6-T4 | Metrics: net return, expectancy, win rate, avg win/loss, profit factor, drawdown, turnover, cost drag, sample size + uncertainty | `learning/metrics.py` | T3 | Matches hand calc on fixture trades | M |
| P6-T5 | Source scoring for Stockify by call type/horizon/regime (incl. missed/unresolved, not just wins) | `learning/sources.py` | T4, P3 | Ambiguous calls not counted as wins | S |
| P6-T6 | Lessons + experiment proposals (rule-based from recurring failure categories); proposals saved, never applied | `learning/proposals.py` | T4 | No code path changes active strategy/risk config | M |
| P6-T7 | Backup (SQLite online backup API) + restore with integrity check | `memory/backup.py` | P2-T3 | Restore round-trip test | S |
| P6-T8 | Restart recovery test: kill mid-job, restart, state intact incl. halts/reservations | `tests/test_recovery.py` | all | §16 crash/restart scenario | S |

---

### Phase 7 — Backtests, dashboard, reports and operations (≈4–5 days)

| ID | Task | Files | Depends | Acceptance tests | Size |
|---|---|---|---|---|---|
| P7-T1 | Backtest engine: daily event loop using PIT data, same strategies/guard/fees/paper fills; frozen run config + data hash | `backtest/engine.py` | P4, P5 | Same run twice → identical result hash | L |
| P7-T2 | Chronological train/validation/holdout + walk-forward; holdout lock flag | `backtest/splits.py` | T1 | Holdout can't be run twice for the same proposal without audit | M |
| P7-T3 | Baselines: cash, buy-and-hold benchmark (KMI-30 if provided), no-trade; cost stress (×1.5, ×2) | `backtest/baselines.py` | T1 | Results table includes baselines | S |
| P7-T4 | Reports: daily/weekly Markdown + CSV per §13 | `reports/*.py` | P5, P6 | Paper labelled; no profit promises | M |
| P7-T5 | Scheduler: job registry (pre-market, post-close, weekly, monthly), idempotent keys, missed-run marking, heartbeat; `launchd` plist template + install script the owner runs manually | `scheduler/*.py`, `scripts/*.sh` | P6 | Double start → one run | M |
| P7-T6 | Streamlit dashboard (loopback): Overview, Stockify inbox, Opportunities, Portfolio & orders, Backtests, Memory & journal, Learning lab, Reports, Settings (read-only policy view), Safety. Big "PAPER MODE" banner | `ui/*.py` | all | Empty states distinguish no-data vs error; synthetic data labelled | L |
| P7-T7 | `scripts/setup.sh`, `start.sh`, `stop.sh`, `backup.sh`; `docs/operations-runbook.md` | scripts, docs | T5 | Fresh-Mac setup works end-to-end | S |
| P7-T8 | End-to-end paper demo on fixtures + restore test | `tests/test_e2e.py` | all | MVP definition of done (§17) met on fixtures | M |

**Phase gate (= MVP done):** owner can start the app, import data, see traceable decisions, run paper + backtest, monitor risk/Shariah, read reports and learning proposals, restart without memory loss, and verify no real trade can occur.

---

### Phases 8–10 — gated, not built now

| Phase | Needs | What we do meanwhile |
|---|---|---|
| 8 Forward paper validation | 30–60+ sessions of daily data the owner imports | Scheduler + reports ready to run daily |
| 9 Broker integration | Written MMK/StockIntel API eligibility, algo-trading rules, fee schedule | Interface + capability flags exist; no adapter |
| 10 Live pilot | Every item in §16 live checklist | Nothing |

---

## Part C — Facts, defaults and open decisions

### Known facts (from spec or inspection)
- Single user, Apple Silicon Mac, PKR 10,000 starting capital, MMK broker via Trade-Flair, Stockify via WhatsApp, Asia/Karachi.
- No broker API, no entitled live feed, no Stockify feed confirmed.

### Proposed defaults (used in simulation only)
- Risk limits exactly as spec §7.2 (0.5% per trade, 1.5% daily, 3% weekly, 8% drawdown, 15% per stock, 30% per sector, 20% cash reserve, 2:1 R:R, 1% aggregate open risk).
- Allocation 50/30/20 as a paper baseline, plus a 1–2-position variant for comparison.
- Settlement T+2, lot size 1 share, tick PKR 0.01 — **unverified**, configurable.
- Fees: placeholder schedule marked UNVERIFIED until MMK's real schedule is supplied.
- Stack: Python 3.11+, SQLite, pandas/NumPy, Streamlit, pytest, Ruff, `uv` if installed else venv. Ollama optional and off by default.

### Open decisions for the owner (see `docs/decisions.md`)
1. **Data source for prices:** owner downloads PSX historical/daily files manually and drops them in `local_data/inbox/` (recommended), vs. something else. No automated scraping of PSX.
2. **Shariah list:** owner supplies the current official KMI/PSX Shariah-compliant list file.
3. **Risk limits:** approve §7.2 defaults for paper simulation.
4. **MMK fee schedule:** needed for realistic costs; until then placeholders.
5. **Sample Stockify messages** for parser tuning.
6. **Where the code lives on the Mac:** a project folder to connect (e.g. `~/Projects/PSX Bot`).

### Timeline (updated)
Phases 2–7 ≈ 17–24 working days of AI-assisted effort, as in the spec. Building against fixtures removes the data dependency for development; real usefulness depends on decisions 1–2.

### Risk register
| Risk | Impact | Mitigation |
|---|---|---|
| No entitled data | Research is limited to what owner imports | Manual drop-folder import; data-sources register |
| Fixture data mistaken for real | Wrong conclusions | `FIXTURE_` tickers, "SYNTHETIC" banner |
| Unverified fees understate costs | Overstated paper returns | UNVERIFIED flag + ×1.5/×2 cost stress in every backtest |
| Overfitting during learning | False edge | Locked holdout, walk-forward, owner approval for promotions |
| Small account (PKR 10k) | Many trades sized to 0 | Report "too small" no-trade reasons; compare 1–2-position variant |
| Mac asleep | Missed jobs | Missed-run marking, no retroactive fills |
