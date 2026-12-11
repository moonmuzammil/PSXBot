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

1. Download the day's closing prices yourself and drop the file into `local_data/inbox/prices/`.
   Stockify exports go into `inbox/stockify/`, news-channel exports into `inbox/news/`.
2. The scheduler (or `psx-agent scheduler tick`) imports the files, runs the paper session, labels outcomes,
   updates lessons, writes `reports/daily/<date>.md` and takes a backup. Missed days are caught up in order.
3. Read the daily report or open the dashboard. Manual tickets: `psx-agent manual tickets`.

Files that cannot be imported (for example a source not yet enabled) are moved to `inbox/rejected/<date>/` and
raise an incident instead of blocking later runs.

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
