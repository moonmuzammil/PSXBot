# Data-source register (spec §4.2)

Every source must be enabled with an entitlement note before anything can be imported from it:
`psx-agent sources enable <id> --note "<why you may use it>"`. Nothing is downloaded automatically.

| Source id | What | How it gets in | Entitlement status | Notes |
|---|---|---|---|---|
| `fixture` | Synthetic test data (`FX_*`) | Generated locally (`psx-agent demo`) | N/A, synthetic | Never shown as real |
| `owner_psx_prices` | Daily OHLCV | Owner downloads from PSX DPS historical / daily downloads, then `psx-agent import bars <file>` | **Owner to confirm** PSX terms allow personal local storage | Generic CSV (date,symbol,open,high,low,close,volume) or PSX pipe format |
| `owner_shariah_list` | Shariah-compliant list (e.g. KMI All Share constituents) | `psx-agent import shariah <file> --list-name ... --effective-from ...` | Official list; owner supplies | Missing symbols stay UNKNOWN (never inferred) |
| `owner_corporate_actions` | Bonus, split, dividend, rights | CSV import | Owner supplies from PSX notices | Used for adjusted indicators and ledger |
| `owner_fundamentals` | Company financials | CSV import (Phase 4) | Owner supplies from filings | Needs published date per fact |
| `owner_calendar` | Trading sessions and holidays | TOML import | PSX notices | Default draft is UNVERIFIED |
| `stockify_group` | Stockify calls | Paste or WhatsApp chat export `.txt` (Phase 3) | Owner's own membership; local only | No WhatsApp automation |
| `stockify_news` | Stockify news | Same as above | Same | Rumours stay unverified |
| `owner_manual_fills` | Fills from Trade-Flair | Manual entry (Phase 5) | Owner's own account | Manual mode reconciliation |

Not used: broker APIs, live feeds, scraping, paid data. See `docs/decisions.md`.
