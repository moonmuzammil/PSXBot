# Agent instructions (PSX Bot)

- Source of truth: `docs/PSX_TRADING_AGENT_PRODUCT_SPEC.md`. Plan: `docs/implementation-plan.md`. Progress: `docs/progress.csv` → run `python3 scripts/render_progress.py` to regenerate `docs/PROGRESS.md`.
- Decisions and open questions: `docs/decisions.md`. Data sources: `docs/data-sources.md`.
- Never add a live broker adapter, credentials, scraping, or any network order path. `LIVE_*` modes must keep raising `LiveTradingDisabled`.
- Money is integer paisa (`psx_agent.core.money`). Never use float for money, fees, cash or P&L.
- Every decision must be reproducible from point-in-time data (`as_of`); no lookahead.
- Risk/Shariah limits live in `src/psx_agent/defaults/risk_policy.toml`; learning code may only *propose* changes.
- Synthetic data uses `FX_*` tickers and the `fixture` source; never present it as real.
- Before finishing a task: `python3 -m pytest` and `ruff check src tests` must pass; update `docs/progress.csv`.
