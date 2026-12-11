"""Daily and weekly reports (spec §12): Markdown for reading, CSV for spreadsheets. Numbers come from the database only."""

from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from pathlib import Path

from ..core.clock import now_iso
from ..core.context import App
from ..core.ids import new_id
from ..core.money import fmt
from ..portfolio.ledger import mark, portfolio_id, positions

BANNER = ("> **PAPER / RESEARCH ONLY.** No live orders can be placed. Fees are an UNVERIFIED placeholder until the broker "
          "schedule is entered. Prices for `FX_*` symbols are synthetic.")


def _write(app: App, kind: str, period: str, md: list[str], tables: dict[str, list[dict]]) -> Path:
    folder = app.settings.reports_dir / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{period}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    for name, rows in tables.items():
        if not rows:
            continue
        with (folder / f"{period}-{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    app.db.execute("INSERT OR IGNORE INTO report_runs(report_id, kind, period, path, created_at) VALUES (?,?,?,?,?)",
                   (new_id("RPT"), kind, period, str(path), now_iso()))
    return path


def _table(rows: list[dict], cols: list[str]) -> list[str]:
    if not rows:
        return ["_None._"]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return out


def _portfolio_section(app: App, as_of: date, namespace: str) -> tuple[list[str], list[dict]]:
    db = app.db
    pid = portfolio_id(db, namespace)
    if not pid:
        return [f"_No {namespace.lower()} portfolio yet._"], []
    s = mark(db, pid, as_of)
    md = [f"Equity **{fmt(s.equity)}** · cash {fmt(s.cash)} (available {fmt(s.available_cash)}) · "
          f"realized {fmt(s.realized_pnl, True)} · unrealized {fmt(s.unrealized_pnl, True)} · fees {fmt(s.fees_total)}"]
    if s.stale_marks:
        md.append(f"⚠️ {s.stale_marks} position(s) marked with stale prices.")
    pos = []
    for sym, p in sorted(positions(db, pid, as_of).items()):
        if p.qty <= 0:
            continue
        plan = db.one("SELECT stop, target, bucket FROM position_plans WHERE portfolio_id=? AND symbol=?", (pid, sym))
        last = db.scalar("SELECT close FROM market_bars WHERE symbol=? AND session_date<=? ORDER BY session_date DESC LIMIT 1",
                         (sym, as_of.isoformat()))
        pos.append({"symbol": sym, "qty": p.qty, "settled": p.settled_qty, "avg_cost": fmt(p.avg_cost), "last": fmt(last),
                    "value": fmt((last or 0) * p.qty), "stop": fmt(plan["stop"]) if plan else "—",
                    "target": fmt(plan["target"]) if plan else "—", "bucket": plan["bucket"] if plan else ""})
    md += ["", *_table(pos, ["symbol", "qty", "settled", "avg_cost", "last", "value", "stop", "target", "bucket"])]
    return md, pos


def daily_report(app: App, as_of: date, namespace: str = "PAPER") -> Path:
    db = app.db
    d = as_of.isoformat()
    md = [f"# Daily report — {d}", "", BANNER, ""]
    halts = [dict(r) for r in db.all("SELECT kind, reason, at FROM halt_events WHERE active=1")]
    if halts:
        md += ["## ⛔ Active halts", "", *_table(halts, ["kind", "reason", "at"]), ""]
    md += ["## Portfolio", ""]
    pmd, pos = _portfolio_section(app, as_of, namespace)
    md += pmd + [""]
    pid = portfolio_id(db, namespace)
    fills = [dict(r) for r in db.all("SELECT symbol, side, qty, price, fees, source FROM fills WHERE portfolio_id=? AND session_date=?",
                                     (pid, d))] if pid else []
    for f in fills:
        f["price"], f["fees"] = fmt(f["price"]), fmt(f["fees"])
    md += ["## Fills today", "", *_table(fills, ["symbol", "side", "qty", "price", "fees", "source"]), ""]
    orders = [dict(r) for r in db.all(
        "SELECT symbol, side, qty, filled_qty, limit_price, state, valid_until FROM orders WHERE portfolio_id=? AND"
        " state IN ('ACKNOWLEDGED','PARTIAL','GUARD_APPROVED','OWNER_APPROVED','UNKNOWN')", (pid,))] if pid else []
    for o in orders:
        o["limit_price"] = fmt(o["limit_price"])
    md += ["## Open orders", "", *_table(orders, ["symbol", "side", "qty", "filled_qty", "limit_price", "state", "valid_until"]), ""]
    dec = [dict(r) for r in db.all(
        "SELECT symbol, strategy_id, action, guard_result, entry_high, stop, target, score, reason_codes_json FROM decisions"
        " WHERE as_of_date=? AND namespace=? AND strategy_id != 'no-trade-baseline' ORDER BY action, score DESC", (d, namespace))]
    cands = [x for x in dec if x["action"] == "BUY_CANDIDATE"]
    for x in cands:
        x["entry_high"], x["stop"], x["target"] = fmt(x["entry_high"]), fmt(x["stop"]), fmt(x["target"])
        x["reasons"] = ", ".join(json.loads(x["reason_codes_json"]))
    md += ["## Candidates", "", *_table(cands, ["symbol", "strategy_id", "entry_high", "stop", "target", "score", "guard_result", "reasons"]),
           "", f"No-trade decisions: {sum(1 for x in dec if x['action'] == 'NO_TRADE')} (see `psx-agent decisions`).", ""]
    sigs = [dict(r) for r in db.all("SELECT symbol, side, state, published_at FROM signals WHERE substr(published_at,1,10)=?", (d,))]
    md += ["## Stockify calls received", "", *_table(sigs, ["symbol", "side", "state", "published_at"]), ""]
    dq = db.scalar("SELECT COUNT(*) FROM data_quality_issues WHERE substr(at,1,10)=?", (d,))
    latest = db.scalar("SELECT MAX(session_date) FROM market_bars")
    md += ["## Data", "", f"Latest price session: {latest}. Data-quality issues logged today: {dq}.", ""]
    lessons = [dict(r) for r in db.all("SELECT category, title FROM lessons ORDER BY updated_at DESC LIMIT 5")]
    md += ["## Recent lessons", "", *_table(lessons, ["category", "title"])]
    return _write(app, "daily", d, md, {"positions": pos, "candidates": [
        {k: v for k, v in x.items() if k != "reason_codes_json"} for x in cands], "fills": fills})


def weekly_report(app: App, as_of: date, namespace: str = "PAPER") -> Path:
    from ..learning.metrics import outcome_stats, portfolio_metrics

    db = app.db
    start = as_of - timedelta(days=as_of.weekday())  # Monday
    period = f"{as_of.isocalendar().year}-W{as_of.isocalendar().week:02d}"
    md = [f"# Weekly review — {period} ({start} to {as_of})", "", BANNER, "", "## Portfolio", ""]
    pmd, pos = _portfolio_section(app, as_of, namespace)
    md += pmd + [""]
    pid = portfolio_id(db, namespace)
    pm = portfolio_metrics(db, pid) if pid else {}
    if pm:
        md += ["## Since start", "", f"Net return {pm['net_return'] * 100:.2f}% · max drawdown {pm['max_drawdown'] * 100:.2f}% · "
               f"cost drag {pm['cost_drag'] * 100:.2f}% · round trips {pm['round_trips']} · time in market {pm['time_in_market'] * 100:.0f}%",
               f"_{pm['note']}_", ""]
        wk = db.all("SELECT session_date, equity FROM equity_snapshots WHERE portfolio_id=? AND session_date BETWEEN ? AND ?"
                    " ORDER BY session_date", (pid, (start - timedelta(days=3)).isoformat(), as_of.isoformat()))
        if len(wk) >= 2:
            md += [f"This week: {fmt(wk[-1]['equity'] - wk[0]['equity'], True)}.", ""]
    stats = [s.to_dict() for s in outcome_stats(db, "strategy_id", namespace)]
    rows = [{"strategy": s["group"], "n": s["n"], "resolved": s["resolved"], "win_rate": s["win_rate"], "ci95": s["win_rate_ci95"],
             "expectancy_bps": s["expectancy_bps"], "se_bps": s["expectancy_se_bps"],
             "sample": "ok" if s["sufficient_sample"] else "small"} for s in stats]
    md += ["## Strategy outcomes (simulated, net of costs)", "",
           *_table(rows, ["strategy", "n", "resolved", "win_rate", "ci95", "expectancy_bps", "se_bps", "sample"]), "",
           "Small samples are not evidence. Nothing is changed automatically.", ""]
    exps = [dict(r) for r in db.all("SELECT exp_id, strategy_id, status, rationale FROM experiments ORDER BY created_at DESC LIMIT 10")]
    md += ["## Experiments awaiting you", "", *_table(exps, ["exp_id", "strategy_id", "status", "rationale"]), ""]
    bts = [dict(r) for r in db.all("SELECT run_id, label, split, created_at FROM backtest_runs ORDER BY created_at DESC LIMIT 5")]
    md += ["## Recent backtests", "", *_table(bts, ["run_id", "label", "split", "created_at"]), ""]
    inc = [dict(r) for r in db.all("SELECT severity, kind, detail, at FROM incidents WHERE resolved_at IS NULL")]
    md += ["## Open incidents", "", *_table(inc, ["severity", "kind", "detail", "at"])]
    return _write(app, "weekly", period, md, {"positions": pos, "strategy_outcomes": rows})
