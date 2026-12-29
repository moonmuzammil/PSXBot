# Operations runbook (Mac, paper trading)

Everything runs locally. There is no broker connection and no live order path in this build.

## First-time setup

```bash
git clone https://github.com/moonmuzammil/PSXBot.git && cd PSXBot
scripts/setup.sh                 # venv, install, init ./local_data
psx-agent demo                   # optional: synthetic FX_* data to try every screen
scripts/start.sh                 # dashboard on http://127.0.0.1:8501
scripts/install_launchd.sh       # optional: run the scheduler every 15 minutes
```

Set `PSX_AGENT_HOME` to keep data somewhere else (for example an encrypted volume). The data folder is git-ignored.

## Daily routine (after the close)

1. Download **Market Summary (Closing) – ZIP** from the PSX data portal (Daily Downloads) and drop the ZIP, unopened, into `local_data/inbox/prices/`.
   Stockify exports go into `inbox/stockify/`, news-channel exports into `inbox/news/`.
2. The scheduler (or `psx-agent scheduler tick`) imports the files, runs the paper session, labels outcomes,
   updates lessons, writes `reports/daily/<date>.md` and takes a backup. Missed days are caught up in order.
3. Read the daily report or open the dashboard. Manual tickets: `psx-agent manual tickets`.

Files that cannot be imported (for example a source not yet enabled) are moved to `inbox/rejected/<date>/` and
raise an incident instead of blocking later runs.

## StockIntel API daily prices (read-only)

StockIntel support allows fetching daily candles through the API (21 Dec 2026). The current plan reaches back only
3 trading days and 20 requests a minute, so run it every trading day after the close (about 16 minutes for the KMI
All Share list). `scripts/stockintel_probe.py` can only log in and read history; any other command raises. It reads
the token from `local_data_real/stockintel.token` and asks for the emailed code in Terminal about once a week.
Drop rows dated today if run before the close, then `psx-agent import bars <csv> --source stockintel_api`.

## Practice fills during market hours (off by default)

`psx-agent watch` checks today's prices for up to 10 stocks about every 2 minutes while the PSX market is open, and
makes practice buys and sells as soon as a price reaches a waiting order's limit, a safety exit or a target. It uses the
same rules as the evening run, so it only makes fills the evening run would also have made, just earlier. The evening run
then skips them and checks each one against the day's final prices (a mismatch opens an `INTRADAY_FILL_MISMATCH`
incident). Shares still can't be sold before they settle. An order that is too big for the volume traded so far waits
for the evening.

- Stocks are chosen in this order: shares held, waiting practice orders, then the newest picks. At most
  `max_symbols` at once and `max_distinct_30d` different stocks in any 30 days. Stocks left out still get the evening run.
- Part-day prices are never stored as market data. Each fill keeps the prices that caused it.
- It reads prices only (`scripts/stockintel_probe.py`), never contacts a PSX website, and runs only in PAPER mode.
- If StockIntel wants the weekly emailed code, the watcher stops and the dashboard says so. Enter the code in Terminal
  with the daily price script, then start the watcher again.

Turn it on only after StockIntel confirms frequent fetching is allowed on your plan. Add to `<home>/config.toml`:

```toml
[live_watch]
enabled = true
```

Start it each trading morning before 09:30 and keep the Mac awake until the close:

```bash
PSX_AGENT_HOME=$PWD/local_data_real scripts/watch_start.sh
PSX_AGENT_HOME=$PWD/local_data_real scripts/watch_stop.sh
```

`psx-agent watch --once` runs a single round. Logs: `<home>/logs/watch.log`. The **Prices now** screen shows what it is
watching and today's fills.

## StockIntel Excel exports (optional second price source)

StockIntel support allows price history through the web app's **Export Excel** button only, not through the API.
In app.stockintel.com go to Market data > Historical Data > Market Summary, pick a date, Preview Data, Export Excel.
Keep the file name as saved (`MarketSummary_Stocks_YYYY-MM-DD.xlsx`): the date is only in the name. Drop it in
`inbox/prices` or run `psx-agent import bars <file>`. It is recorded under the `stockintel_exports` source, which
must be enabled once with a note on what StockIntel allowed. The plan limits exports per day.

## Stockify from WhatsApp Desktop (automatic, read-only)

The scheduler can read the Stockify chat straight from WhatsApp Desktop's local database on this Mac. It copies
the database to a temp folder each time and reads the copy, so WhatsApp's files are never written and WhatsApp is
never automated or contacted. Calls go through the same parser, confirmation rules, Shariah check and risk guard as
pasted messages; nothing is traded on a call by itself.

1. Install WhatsApp Desktop from the App Store, sign in, and keep it open or in the background so chats sync.
2. Give **Full Disk Access** (System Settings → Privacy & Security → Full Disk Access):
   - to **Terminal**, for running `psx-agent` by hand;
   - to the Python the scheduler uses. `psx-agent whatsapp check` prints its path; add it with the **+** button
     (press Cmd-Shift-G in the file picker to paste the path).
3. Find the exact chat name: `psx-agent whatsapp chats`.
4. Turn it on in `local_data/config.toml`:
   ```toml
   [whatsapp]
   enabled = true
   group_chats = ["<exact Stockify group name>"]
   news_chats = []          # add the news channel's name if it appears in `whatsapp chats`
   ```
5. Allow the source once: `psx-agent sources enable stockify_group --note "my own Stockify membership, read locally"`.
6. Test: `psx-agent whatsapp check`, then `psx-agent whatsapp poll`.

It polls every 5 minutes from 08:45 to 17:30 PKT on trading days and every 30 minutes otherwise. The first read goes
back 30 days. If reading fails (permission removed, WhatsApp updated its database layout), one WHATSAPP_READ_FAILED
incident is raised and shown on the dashboard. **Fallback:** export the chat from WhatsApp (chat → More → Export
chat → Without media) and drop the .txt into `local_data/inbox/stockify/`; it is deduplicated against what the reader
already saw only when timestamps match, so prefer one route at a time.

To wake the Mac before the open: `PSX_WAKE=1 scripts/setup.sh` schedules a 09:00 PKT weekday wake with `pmset`
(undo with `sudo pmset repeat cancel`). The Mac must be plugged in and not shut down.

## Weekly

- `reports/weekly/<year>-W<week>.md` is written after Friday's session.
- Review lessons and experiments (`psx-agent lessons`, `psx-agent experiments list`).
- Validate an experiment: `psx-agent backtest validate --experiment EXP-...`. Approve for paper only after it passes:
  `psx-agent experiments approve EXP-...`. Nothing is ever applied automatically.

## Backtests

| Command | What it does |
|---|---|
| `psx-agent backtest` | Full period, same research → guard → paper broker path, in a scratch copy of the DB |
| `psx-agent backtest train` / `validation` | 60% / 20% splits after a 200-session warm-up |
| `psx-agent backtest holdout` | Last 20%. Each exact config may run once; reruns are refused |
| `psx-agent backtest walk-forward --window 60` | Consecutive out-of-sample windows and their consistency |
| `psx-agent backtest stress` | Costs ×1, ×1.5, ×2 |

Every run stores its config, a hash of the input data and a hash of the result, so reruns can be compared.

## Safety controls

- Kill switch: dashboard → Safety, or `psx-agent halt --reason "..."`. Blocks all new orders at once.
- Loss halts (daily 1.5%, weekly 3%, drawdown 8% by default) persist until cleared with a note:
  `psx-agent halts` then `psx-agent halts --clear HALT-... --note "why it is safe"`.
- Backtests ignore your halts on purpose (they replay history in a scratch copy) and never change them.

## Backups and restore

- Automatic: daily after the close (keeps 14). Manual: `scripts/backup.sh` (set `BACKUP_COPY_TO` to copy off-disk).
- Restore: stop the dashboard and scheduler, then `psx-agent restore local_data/backups/psx_agent-<stamp>.db`.
  The backup is verified (integrity check + sha256 manifest) first, and the current database is kept aside as
  `psx_agent.db.before-restore-<time>`.

## Health checks

```bash
psx-agent status                 # data freshness, portfolio, halts
psx-agent scheduler status       # last heartbeat, last end-of-day, failed jobs
psx-agent dq                     # data-quality issues
```

If the heartbeat is older than ~30 minutes during the day, check `local_data/logs/scheduler.log` and
`launchctl list | grep psxagent`. To stop scheduling: `scripts/install_launchd.sh --remove`.

## Stopping everything

```bash
scripts/stop.sh
scripts/install_launchd.sh --remove
```
