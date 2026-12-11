# PSX Bot

Local-first research and **paper-trading** assistant for the Pakistan Stock Exchange.
**Live trading is not implemented**: there is no broker connection, and live modes refuse to start.

- Spec: `docs/PSX_TRADING_AGENT_PRODUCT_SPEC.md`
- Plan: `docs/implementation-plan.md` · Progress: `docs/PROGRESS.md`
- Decisions/open questions: `docs/decisions.md` · Data sources: `docs/data-sources.md`

## Install (macOS, Python 3.11+)

```bash
cd PSXBot
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[ui,dev]"
psx-agent init
```

## Try it with synthetic data

```bash
psx-agent demo        # loads FX_* synthetic tickers (not market data)
psx-agent status
```

## Use your own files

```bash
psx-agent sources enable owner_psx_prices --note "Downloaded by me from PSX DPS for personal research"
psx-agent import bars ~/Downloads/closing_rates.csv
psx-agent sources enable owner_shariah_list --note "Official KMI All Share list"
psx-agent import shariah ~/Downloads/kmi_all_share.csv --list-name KMI_ALL_SHARE_2026H2 --effective-from 2026-07-01
psx-agent dq          # data-quality issues
```

Data lives in `./local_data` (or `$PSX_AGENT_HOME`) and is git-ignored.

## Daily use

```bash
scripts/start.sh                       # dashboard on http://127.0.0.1:8501
psx-agent scheduler tick               # import inbox files, paper session, learning, report, backup
psx-agent backtest                     # replay history (also: train, validation, holdout, walk-forward, stress)
psx-agent report daily                 # Markdown + CSV in local_data/reports
psx-agent whatsapp check               # optional: read Stockify from WhatsApp Desktop (read-only, see runbook)
```

See `docs/operations-runbook.md` for the full routine, scheduler install, backups and safety controls.

## Develop

```bash
python3 -m pytest
ruff check src tests
```
