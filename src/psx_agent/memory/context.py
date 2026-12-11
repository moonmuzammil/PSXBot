"""Compact context packets (spec §8.1): pinned policy first, then state, facts, analogues, lessons, source updates.

Used for reports and the optional local summarizer. Missing evidence stays missing; numbers come from the database.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date

from ..core.context import App
from ..portfolio.ledger import mark, portfolio_id


def build_context(app: App, as_of: date, symbol: str | None = None, namespace: str = "PAPER", limit: int = 5) -> dict:
    db, st = app.db, app.settings
    pol = asdict(st.risk)
    packet: dict = {
        "pinned_policy": {
            "mode": str(st.mode), "live_trading": "NOT AVAILABLE", "risk_policy": pol,
            "shariah": "long-only, cash-funded, no shorting/margin/derivatives, no same-day round trips, verified list required",
            "fee_schedule_verified": st.fees.verified,
        },
        "as_of": as_of.isoformat(),
    }
    pid = portfolio_id(db, namespace)
    if pid:
        s = mark(db, pid, as_of)
        packet["state"] = {"equity": s.equity, "cash": s.cash, "available_cash": s.available_cash, "exposures": s.exposures,
                           "halts": [dict(h) for h in db.all("SELECT kind, reason, at FROM halt_events WHERE active=1")],
                           "open_orders": db.scalar("SELECT COUNT(*) FROM orders WHERE portfolio_id=? AND state IN ('ACKNOWLEDGED','PARTIAL','GUARD_APPROVED','OWNER_APPROVED','UNKNOWN')", (pid,))}
    if symbol:
        bar = db.one("SELECT * FROM market_bars WHERE symbol=? AND session_date <= ? ORDER BY session_date DESC LIMIT 1", (symbol, as_of.isoformat()))
        packet["facts"] = {"last_bar": dict(bar) if bar else None,
                           "data_age_days": (as_of - date.fromisoformat(bar["session_date"])).days if bar else None}
        packet["analogous_decisions"] = [
            {"decision_id": d["decision_id"], "as_of": d["as_of_date"], "strategy": d["strategy_id"], "action": d["action"],
             "reasons": json.loads(d["reason_codes_json"]), "outcome": d["status"], "net_bps": d["net_return_bps"]}
            for d in db.all("SELECT d.*, o.status, o.net_return_bps FROM decisions d LEFT JOIN outcomes o USING(decision_id)"
                            " WHERE d.symbol=? AND d.as_of_date < ? AND d.namespace NOT LIKE 'BT:%' ORDER BY d.as_of_date DESC LIMIT ?",
                            (symbol, as_of.isoformat(), limit))]
        packet["source_updates"] = [dict(r) for r in db.all(
            "SELECT signal_id, side, state, published_at FROM signals WHERE symbol=? ORDER BY published_at DESC LIMIT ?", (symbol, limit))]
        packet["news"] = [dict(r) for r in db.all(
            "SELECT news_id, headline, category, sentiment, is_rumour, published_at FROM news_items WHERE symbols_json LIKE ?"
            " ORDER BY published_at DESC LIMIT ?", (f'%"{symbol}"%', limit))]
    packet["lessons"] = [dict(r) for r in db.all("SELECT lesson_id, category, title, sample_size FROM lessons ORDER BY updated_at DESC LIMIT ?", (limit,))]
    return packet
