# Decisions waiting for the owner

Building continues while these are open. Each has a working default so nothing is blocked; the default stays until
you decide. Non-critical choices I made myself are logged in `docs/decisions.md`.

## Critical (affect real money, compliance or real research results)

### PD-1. Where real PSX prices come from (O-1)
- **Why it matters:** every result so far uses synthetic `FX_*` data. Real research needs real end-of-day files.
- **Options:** (a) you download daily/historical files yourself from PSX and drop them in `local_data/inbox/prices/`;
  (b) a paid licensed data vendor; (c) no prices until broker API access.
- **Recommendation:** (a) now, (b) later if daily downloading gets tedious. No scraping of restricted PSX pages.
- **What I need:** one sample file so I can confirm the import format, and `psx-agent sources enable owner_psx_prices --note "..."`.

### PD-2. Official Shariah list (O-2)
- **Why it matters:** without a current list every stock is UNKNOWN and the guard blocks all buys (by design).
- **Options:** KMI All Share constituents file; your Shariah adviser's list; both (conflicts are blocked).
- **Recommendation:** KMI All Share list, refreshed at each recomposition, plus your adviser's confirmation of the mechanism.

### PD-3. Broker fee schedule (O-4)
- **Why it matters:** fees are an UNVERIFIED placeholder (0.15% commission, PKR 0.03/share minimum, 15% sales tax,
  CDC and levies, 10 bps slippage). On a small account costs dominate results.
- **What I need:** the MMK commission schedule (screenshot or PDF). I'll enter it into `fees.toml` and mark it verified.

### PD-4. Paper risk limits (O-3)
- **Current:** spec §7.2 defaults: 0.5% risk per trade, 15% per stock, 30% per sector, halts at 1.5% daily / 3% weekly / 8% drawdown.
- **Recommendation:** keep these for paper. Revisit only after 30+ resolved paper trades.

### PD-5. Live trading prerequisites (not started, by design)
- Broker API eligibility (MMK / StockIntel), PSX/SECP algorithmic-trading obligations, Shariah adviser sign-off on
  settlement and intraday rules, and an entitled live feed. Nothing live will be built until you clear these.

## Needs you at the Mac (testing paused until you say)

### PD-6. Install and verify on the Mac (P1-T2, P7-T9) — DONE 2026-12-14
- Connect the code folder (for example `~/Projects/PSX Bot`), then run `scripts/setup.sh`, `psx-agent demo`,
  `scripts/start.sh`, and optionally `scripts/install_launchd.sh`. Takes about 10 minutes.

### PD-8. Check the WhatsApp Desktop reader on your Mac
- Built and tested against a database shaped like WhatsApp Desktop's, but WhatsApp's real layout is not public.
  On the Mac: grant Full Disk Access, run `psx-agent whatsapp chats` and `psx-agent whatsapp poll`, and check the
  calls look right in the dashboard's Stockify inbox. If the layout differs, I'll adjust the reader; the export
  fallback works meanwhile.
- Also worth asking Stockify whether they offer an email or Telegram feed: that would be the official route.

### PD-7. Real Stockify samples (O-5)
- A few exported messages (any personal details removed) would let me tune the parser to the group's real formats.
  The parser works on synthetic formats today.

## Non-critical choices I made (change any of them anytime)

- Backtest warm-up 200 sessions; splits 60/20/20; holdout runs once per exact config.
- Experiment pass rule: at least 10 trades, better validation expectancy, drawdown no worse than 1.25×, better net at 1.5× costs.
- Scheduler runs every 15 minutes; end-of-day work after 17:00 PKT; missing-price warning after 20:00 PKT on trading days.
- Backups daily after the close, keeping 14.
- Dashboard on 127.0.0.1:8501 only.
