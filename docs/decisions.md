# Decisions, approvals and open blockers

## Decision log

| ID | Date | Decision | By | Notes |
|---|---|---|---|---|
| D-001 | 2026-12-11 | Build MVP Phases 1–7 now; live execution stays disabled | Owner | "can we build the rest of things for now?" |
| D-002 | 2026-12-11 | Organise plan by modules, phases and tasks | Owner | See `implementation-plan.md` |
| D-003 | 2026-12-11 | Development uses synthetic fixtures (`FX_*` tickers) until owner supplies real files | Engineering | Fixtures always labelled synthetic |
| D-005 | 2026-12-11 | Stockify calls parsed with confidence ≥80, a known symbol, entry and stop, and no warning flags are auto-accepted as ACTIVE; everything else waits for owner review. Short calls are research only. | Engineering | Keeps owner effort low; owner can cancel any call |
| D-006 | 2026-12-11 | One position per symbol (no adding, no averaging down); shares can be sold only after settlement (possession); stops are simulated on daily bars with the stop assumed first when stop and target fall in one bar | Engineering | Conservative per spec §7.1, §10 |
| D-007 | 2026-12-11 | Stockify calls can be read automatically from WhatsApp Desktop's local database: read-only copy, configured chats only, through the normal inbox and gates; off by default; no WhatsApp Web automation; export .txt stays as fallback | Owner (option 1) | Owner wants calls without manual pasting; avoids account-ban risk |
| D-008 | 2026-12-19 | When PSX's official close lies outside the day's traded high-low (thin stocks; same values in PSX and StockIntel files), keep the row: use the official close and stretch high/low to include it, with a CLOSE_OUTSIDE_RANGE warning. Open outside the range or high below low is still rejected. | Engineering | Rejecting lost 6 KMI stocks' prices on 17 Dec alone, slowing history; the close is the official price |
| D-009 | 2026-12-21 | Indicators use dividend-adjusted (total-return) prices by default, as well as split/bonus/rights adjustment. Fills, stops and targets stay on raw prices. | Engineering | On real data 94 cash dividends read as price falls and skewed signals (HUBC, BPL, BFMOD, ORM) |
| D-004 | 2026-12-11 | No live adapter module exists in the codebase during MVP | Engineering | Enforced by `test_live_lockout.py` |

## Open decisions (owner)

| ID | Question | Proposed default | Blocking? |
|---|---|---|---|
| O-1 | How do PSX prices get in? | Owner downloads PSX historical/daily files and drops them in `local_data/inbox/` | Not for development; yes for real research |
| O-2 | Shariah eligibility list | Owner supplies current official list file | Same as O-1 |
| O-3 | Risk limits for paper | Spec §7.2 defaults | No |
| O-4 | MMK fee schedule | Placeholder, flagged UNVERIFIED | No (affects realism) |
| O-5 | Sample Stockify messages | Synthetic formats | No (affects parser accuracy) |
| O-6 | Code location on Mac | Connect a folder such as `~/Projects/PSX Bot` | Needed to run on the Mac |

## External blockers (live trading only)

- MMK / StockIntel API eligibility (spec §4.1, §18)
- Algorithmic trading obligations (PSX/SECP)
- Shariah adviser confirmation on mechanism, settlement, intraday
- Entitled live feed
