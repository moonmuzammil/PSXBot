# Build progress

Generated from `docs/progress.csv` by `scripts/render_progress.py`. Live view: the PSX Bot build progress dashboard.

**MVP (Phases 1–7):** 62/63 tasks done (98%). **All tasks:** 62/66.

Legend: ✅ done · 🔄 in progress · ⛔ blocked · ⬜ not started

## Phase 1 — Discovery & planning (6/6)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P1-T1 | `docs` | Read spec and inspect project folder |  |
| ✅ | P1-T2 | `docs` | Inspect Mac environment | Apple Silicon, macOS 26.6, 32 GB RAM, Python 3.12 via Homebrew |
| ✅ | P1-T3 | `docs` | Write implementation plan | docs/implementation-plan.md |
| ✅ | P1-T4 | `docs` | Record decisions and blockers | docs/decisions.md |
| ✅ | P1-T5 | `docs` | Data-source register | docs/data-sources.md |
| ✅ | P1-T6 | `docs` | GitHub repo and progress tracker | moonmuzammil/PSXBot |

## Phase 2 — Foundation & data (10/10)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P2-T1 | `core` | Repo skeleton, tooling, README, AGENTS.md |  |
| ✅ | P2-T2 | `core` | Settings, modes, money in paisa, clock, lock, redacting logs |  |
| ✅ | P2-T3 | `memory` | SQLite with migrations and schema version |  |
| ✅ | P2-T4 | `ingestion` | Source registry, raw events, dedup, data-quality log |  |
| ✅ | P2-T5 | `market` | Instruments and daily price import with validation |  |
| ✅ | P2-T6 | `market` | Trading calendar with sessions and holidays | Draft hours UNVERIFIED until owner confirms from PSX |
| ✅ | P2-T7 | `market` | Corporate actions and adjusted prices |  |
| ✅ | P2-T8 | `shariah` | Shariah eligibility history and point-in-time lookup |  |
| ✅ | P2-T9 | `ingestion` | Synthetic test fixtures (clearly labelled) | FX_* tickers, fixture source |
| ✅ | P2-T10 | `cli` | CLI: init, import, status |  |

## Phase 3 — Stockify inbox (6/6)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P3-T1 | `stockify` | Raw message store (paste / chat export / CSV) |  |
| ✅ | P3-T2 | `stockify` | Call parser with per-field confidence | Golden tests on common formats; tune with real samples |
| ✅ | P3-T3 | `stockify` | Call lifecycle and revisions |  |
| ✅ | P3-T4 | `stockify` | Short-call and prompt-injection safety |  |
| ✅ | P3-T5 | `stockify` | News items with materiality and rumour flag |  |
| ✅ | P3-T6 | `cli` | Owner confirmation of uncertain fields |  |

## Phase 4 — Research & strategy (9/9)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P4-T1 | `research` | Indicators: SMA, EMA, RSI, MACD, ATR, volume, S/R |  |
| ✅ | P4-T2 | `research` | Point-in-time data access (no lookahead) |  |
| ✅ | P4-T3 | `market` | Eligible and liquid universe |  |
| ✅ | P4-T4 | `research` | Market regime detection |  |
| ✅ | P4-T5 | `research` | Fundamentals facts import |  |
| ✅ | P4-T6 | `strategies` | Strategies v1 (pullback, breakout, medium-term, Stockify eval, no-trade) | Parameters are hypotheses, versioned in defaults/strategies |
| ✅ | P4-T7 | `strategies` | Decision records with evidence and reason codes |  |
| ✅ | P4-T8 | `research` | Optional local LLM summaries with fallback | Ollama on loopback, off by default; deterministic fallback |
| ✅ | P4-T9 | `cli` | CLI: research, decide |  |

## Phase 5 — Risk & paper execution (10/10)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P5-T1 | `risk` | Fee and cost model | Placeholder schedule flagged UNVERIFIED |
| ✅ | P5-T2 | `risk` | Position sizing (whole lots; never rounds up) |  |
| ✅ | P5-T3 | `portfolio` | Cash ledger, positions, settlement, equity | Settlement T+2 (unverified); possession enforced |
| ✅ | P5-T4 | `risk` | Independent hard guard with reason codes |  |
| ✅ | P5-T5 | `risk` | Persistent loss halts |  |
| ✅ | P5-T6 | `execution` | Execution interface and order state machine |  |
| ✅ | P5-T7 | `execution` | Paper broker with conservative fills | Daily bars; stop wins when both touched; partial fills |
| ✅ | P5-T8 | `execution` | Manual ticket workflow for Trade-Flair |  |
| ✅ | P5-T9 | `execution` | Live trading lockout (tested) |  |
| ✅ | P5-T10 | `cli` | Kill switch |  |

## Phase 6 — Memory & learning (8/8)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P6-T1 | `memory` | Full-text search over research and decisions | Built early for the Stockify inbox |
| ✅ | P6-T2 | `memory` | Pinned policy and context packets | psx-agent context |
| ✅ | P6-T3 | `learning` | Outcome labelling | Frozen decisions; pending re-evaluated, resolved never rewritten |
| ✅ | P6-T4 | `learning` | Performance metrics with sample size | Wilson CI, SE, 30-outcome minimum; ambiguous bars count as losses |
| ✅ | P6-T5 | `learning` | Stockify source scoring | Every call counts, untriggered included |
| ✅ | P6-T6 | `learning` | Lessons and experiment proposals (never auto-applied) | Saved only; paper approval needs a validation pass |
| ✅ | P6-T7 | `memory` | Backup and restore | Online backup with sha256 manifest; current DB kept aside on restore |
| ✅ | P6-T8 | `memory` | Crash and restart recovery test | Crash mid-session rolls back; rerun reconciles |

## Phase 7 — Dashboard backtests & ops (13/14)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ✅ | P7-T1 | `backtest` | Backtest engine | Scratch-copy replay, cached point-in-time features, data and result hashes |
| ✅ | P7-T2 | `backtest` | Train / validation / holdout and walk-forward | Holdout runs once per config, logged |
| ✅ | P7-T3 | `backtest` | Baselines and cost stress | Cash, index buy-and-hold, no-trade; costs x1.5 and x2 |
| ✅ | P7-T4 | `reports` | Daily and weekly reports | Markdown + CSV in reports/ |
| ✅ | P7-T5 | `scheduler` | Scheduler and launchd template | Idempotent jobs, catch-up, heartbeat; launchd template not auto-installed |
| ✅ | P7-T6 | `ui` | Streamlit dashboard | Plain-language Home, Prices now (read-only StockIntel, display only), Stock picks, My trades, Safety, Help; 6 advanced screens behind a switch; practice-mode banner |
| ✅ | P7-T7 | `ops` | Setup, start, stop, backup scripts and runbook | scripts/*.sh and docs/operations-runbook.md |
| ✅ | P7-T8 | `ops` | End-to-end paper demo and restore test | Scheduled demo days, backup, restore |
| ✅ | P7-T9 | `ops` | Install and verify on the Mac | Installed in ~/Documents/Projects/PSXBot; 87 tests pass; dashboard up |
| ✅ | P7-T10 | `ingestion` | Read Stockify from WhatsApp Desktop (read-only) | Copies the local DB, reads configured chats, same inbox and gates; export fallback |
| ⛔ | P7-T11 | `ingestion` | Check the WhatsApp reader on the Mac | Needs Full Disk Access and the real chat on the Mac |
| ✅ | P7-T12 | `ingestion` | Import StockIntel Market Summary Excel exports | Date from file name; unknown symbols kept as OTHER until a PSX file classifies them; StockIntel allows Excel only (no API history) and limits exports per day |
| ✅ | P7-T13 | `learning` | Follow skipped picks as shadow trades | Each pick counted once; separate from the paper portfolio; shown on My trades |
| ✅ | P7-T14 | `execution` | Practice fills during market hours from StockIntel prices | Off by default; same fill rules as the evening; never fills twice; checked against the final bar; dashboard reuses its prices; leftover sales cancelled |

## Phase 8 — Forward paper validation (0/1)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ⛔ | P8-T1 | `ops` | Run 30–60+ sessions of paper trading | Needs MVP and daily price files |

## Phase 9 — Broker integration (0/1)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ⛔ | P9-T1 | `execution` | Confirm MMK / StockIntel API eligibility | Needs written broker confirmation |

## Phase 10 — Live pilot (0/1)

| | Task | Module | Title | Note |
|---|---|---|---|---|
| ⛔ | P10-T1 | `execution` | Owner-approved limited live pilot | Needs every live activation checklist item |

## By module

| Module | Done | Total |
|---|---:|---:|
| `backtest` | 3 | 3 |
| `cli` | 4 | 4 |
| `core` | 2 | 2 |
| `docs` | 6 | 6 |
| `execution` | 5 | 7 |
| `ingestion` | 4 | 5 |
| `learning` | 5 | 5 |
| `market` | 4 | 4 |
| `memory` | 5 | 5 |
| `ops` | 3 | 4 |
| `portfolio` | 1 | 1 |
| `reports` | 1 | 1 |
| `research` | 5 | 5 |
| `risk` | 4 | 4 |
| `scheduler` | 1 | 1 |
| `shariah` | 1 | 1 |
| `stockify` | 5 | 5 |
| `strategies` | 2 | 2 |
| `ui` | 1 | 1 |
