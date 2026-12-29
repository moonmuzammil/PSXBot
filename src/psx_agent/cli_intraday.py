"""`psx-agent watch`: practice fills during market hours (paper only, read-only prices)."""

from __future__ import annotations

import signal
import threading


def cmd_watch(args) -> int:
    from .cli import _app
    from .core.modes import Mode
    from .intraday.watcher import CodeNeeded, run, run_round, watch_settings
    from .ui.prices_now import open_client

    app = _app(args)
    ws = watch_settings(app)
    if not ws.enabled:
        print("Watching during market hours is off. Turn it on with [live_watch] enabled = true in config.toml,"
              " only after StockIntel confirms frequent price fetching is allowed on your plan.")
        return 2
    if app.settings.mode is not Mode.PAPER:
        print("Watching during market hours works only in PAPER mode.")
        return 2
    token = app.settings.home / "stockintel.token"
    if not token.exists() or not app.db.scalar("SELECT enabled FROM sources WHERE source_id='stockintel_api'"):
        print("It needs the StockIntel token in the data folder and the stockintel_api source switched on.")
        return 2

    def connect():
        return open_client(token)

    if args.once:
        try:
            r = run_round(app, connect)
        except CodeNeeded:
            print("StockIntel wants the weekly emailed code. Enter it in Terminal with the daily price script, then try again.")
            return 3
        print(f"{r.at} market {'open' if r.market_open else 'closed'}; watched {', '.join(r.watched) or 'nothing'}")
        for f in r.fills:
            print("  FILL", f)
        if r.left_out:
            print("  left out by the limits:", ", ".join(r.left_out))
        return 0
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    print(f"Watching up to {ws.max_symbols} stocks every {ws.poll_seconds} s while the market is open. Practice only. Ctrl-C to stop.",
          flush=True)
    try:
        return run(app, connect, stop=stopping.is_set, sleep=stopping.wait, log=lambda m: print(m, flush=True))
    except KeyboardInterrupt:
        return 0


def register(sub) -> None:
    s = sub.add_parser("watch", help="practice fills during market hours from StockIntel prices (paper only; off by default)")
    s.add_argument("--once", action="store_true", help="run one round and exit")
    s.set_defaults(fn=cmd_watch)
