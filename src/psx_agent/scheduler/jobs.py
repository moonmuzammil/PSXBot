"""Local scheduler (spec §13): one `tick` runs whatever is due. Safe to call every few minutes from launchd.

- Every job has an idempotent key (name:period). A job that finished OK never runs again for that period.
- A crashed job (RUNNING for over an hour) is retried. Failures are recorded with the error and raise an incident.
- End-of-day work catches up missed sessions in order (up to 10 per tick) after the last completed one.
- A heartbeat is written on every tick so the dashboard can show when the scheduler last ran.
"""

from __future__ import annotations

import shutil
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from ..core.clock import PKT, now_iso
from ..core.context import App
from ..core.lock import ProcessLock
from ..execution.incidents import open_incident
from ..market.calendar import active_calendar

EOD_AFTER = time(17, 0)          # PKT; after the close and the end-of-day files
DATA_LATE_AFTER = time(20, 0)    # PKT; warn if today's prices are still missing
MAX_CATCH_UP = 10


@dataclass
class TickReport:
    ran: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def heartbeat(app: App, name: str = "scheduler", detail: str = "") -> None:
    app.db.execute("INSERT INTO heartbeats(name, at, detail) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET at=excluded.at, detail=excluded.detail",
                   (name, now_iso(), detail))


def _status(app: App, key: str) -> str | None:
    r = app.db.one("SELECT status, started_at FROM job_runs WHERE job_key=?", (key,))
    if r is None:
        return None
    if r["status"] == "RUNNING" and r["started_at"] and \
            datetime.fromisoformat(r["started_at"]) < datetime.fromisoformat(now_iso()) - timedelta(hours=1):
        return "STALE"
    return r["status"]


def run_job(app: App, name: str, period: str, fn: Callable[[], str | None], rep: TickReport) -> bool:
    key = f"{name}:{period}"
    st = _status(app, key)
    if st in ("OK", "RUNNING", "MISSED"):
        rep.skipped.append(key)
        return st == "OK"
    app.db.execute("INSERT INTO job_runs(job_key, job_name, period, status, started_at) VALUES (?,?,?,'RUNNING',?)"
                   " ON CONFLICT(job_key) DO UPDATE SET status='RUNNING', started_at=excluded.started_at, detail=NULL",
                   (key, name, period, now_iso()))
    try:
        detail = fn() or ""
    except Exception as e:  # recorded, surfaced, and retried on the next tick
        app.db.execute("UPDATE job_runs SET status='FAILED', finished_at=?, detail=? WHERE job_key=?",
                       (now_iso(), traceback.format_exc()[-2000:], key))
        open_incident(app.db, "WARN", "JOB_FAILED", f"{key}: {e}")
        rep.failed.append(key)
        return False
    app.db.execute("UPDATE job_runs SET status='OK', finished_at=?, detail=? WHERE job_key=?", (now_iso(), detail[:2000], key))
    rep.ran.append(key)
    return True


def _trading_day(app: App, d: date) -> bool:
    cal = active_calendar(app.db, d)
    t = cal.is_trading_day(d) if cal else None
    return d.weekday() < 5 if t is None else t


def whatsapp_poll(app: App, now: datetime, rep: TickReport) -> None:
    """Read new Stockify messages from WhatsApp Desktop (read-only), often during market hours, less often otherwise."""
    from ..ingestion.stockify.whatsapp_desktop import poll, settings_of

    w = settings_of(app)
    if not w["enabled"]:
        return
    market = _trading_day(app, now.date()) and time(8, 45) <= now.time() <= time(17, 30)
    every = int(w.get("market_poll_minutes", 5) if market else w.get("off_hours_poll_minutes", 30))
    last = app.db.get_state("whatsapp:last_attempt")
    if last and datetime.fromisoformat(last) > now - timedelta(minutes=every) + timedelta(seconds=30):
        return
    app.db.set_state("whatsapp:last_attempt", now.isoformat())
    try:
        r = poll(app)
    except Exception as e:  # one open incident at a time; cleared by the owner after fixing access
        if not app.db.scalar("SELECT 1 FROM incidents WHERE kind='WHATSAPP_READ_FAILED' AND resolved_at IS NULL"):
            open_incident(app.db, "WARN", "WHATSAPP_READ_FAILED", str(e)[:500])
        rep.notes.append(f"WhatsApp read failed: {e}")
        return
    heartbeat(app, "whatsapp", r.summary()[:500])
    if not r.skipped_unchanged:
        rep.notes.append(f"WhatsApp: {r.summary()}")


def import_inbox(app: App) -> str:
    """Import files the owner dropped into <home>/inbox/{prices,stockify,news}/ and move them to inbox/processed/."""
    from ..ingestion.importers import import_bars_file
    from ..ingestion.stockify.importer import ingest_file

    done = []
    for sub, fn in (("prices", lambda p: import_bars_file(app, p)), ("stockify", lambda p: ingest_file(app, p, "GROUP")),
                    ("news", lambda p: ingest_file(app, p, "NEWS_CHANNEL"))):
        folder = app.settings.inbox / sub
        folder.mkdir(parents=True, exist_ok=True)
        for p in sorted(folder.iterdir()):
            if not p.is_file() or p.name.startswith("."):
                continue
            try:
                fn(p)
                outcome = "processed"
            except Exception as e:  # a bad or not-yet-allowed file must not block every later tick
                outcome = "rejected"
                open_incident(app.db, "WARN", "INBOX_FILE_REJECTED", f"{sub}/{p.name}: {e}")
            dest = app.settings.inbox / outcome / app.clock.today_pkt().isoformat()
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), dest / p.name)
            done.append(f"{sub}/{p.name} {outcome}")
    return ", ".join(done)


def _eod(app: App, session: date) -> str:
    from ..execution.runner import run_session
    from ..learning.outcomes import label_outcomes
    from ..learning.proposals import generate
    from ..reports.build import daily_report

    r = run_session(app, session)
    label_outcomes(app, session)
    generate(app)
    path = daily_report(app, session)
    return f"equity {r.equity} orders {len(r.orders)} fills {len(r.fills)} report {path.name}"


def tick(app: App, now: datetime | None = None) -> TickReport:
    from ..memory.backup import backup
    from ..reports.build import weekly_report

    now = (now or app.clock.now()).astimezone(PKT)
    today = now.date()
    rep = TickReport()
    with ProcessLock(app.settings.lock_path):
        heartbeat(app, detail=now.isoformat())
        if _inbox_has_files(app):
            run_job(app, "import_inbox", now.strftime("%Y-%m-%dT%H:%M:%S"), lambda: import_inbox(app), rep)

        whatsapp_poll(app, now, rep)

        # end of day for every session with prices that has not been processed yet
        last_ok = app.db.scalar("SELECT MAX(period) FROM job_runs WHERE job_name='eod' AND status='OK'")
        if last_ok:
            pending = [r[0] for r in app.db.all("SELECT DISTINCT session_date FROM market_bars WHERE session_date > ? ORDER BY 1",
                                                (last_ok,))]
        else:
            latest = app.db.scalar("SELECT MAX(session_date) FROM market_bars")
            pending = [latest] if latest else []
        pending = [d for d in pending if d < today.isoformat() or now.time() >= EOD_AFTER]
        if len(pending) > MAX_CATCH_UP:
            rep.notes.append(f"{len(pending)} sessions behind; catching up {MAX_CATCH_UP} this run")
        for d in pending[:MAX_CATCH_UP]:
            if not run_job(app, "eod", d, lambda d=d: _eod(app, date.fromisoformat(d)), rep):
                break  # keep sessions in order

        # warn once if today's prices are missing late in the evening
        cal = active_calendar(app.db, today)
        trading = cal.is_trading_day(today) if cal else today.weekday() < 5
        if trading and now.time() >= DATA_LATE_AFTER and not app.db.scalar("SELECT 1 FROM market_bars WHERE session_date=?",
                                                                           (today.isoformat(),)):
            key = f"data_check:{today.isoformat()}"
            if _status(app, key) is None:
                app.db.execute("INSERT INTO job_runs(job_key, job_name, period, status, started_at, finished_at, detail)"
                               " VALUES (?,?,?,'MISSED',?,?,?)", (key, "data_check", today.isoformat(), now_iso(), now_iso(),
                                                                  "no price file for today"))
                open_incident(app.db, "WARN", "DATA_MISSING", f"No prices for {today}. Drop the day's file in inbox/prices.")
                rep.notes.append("today's prices are missing")

        last_session = app.db.scalar("SELECT MAX(period) FROM job_runs WHERE job_name='eod' AND status='OK'")
        if last_session:
            ls = date.fromisoformat(last_session)
            iso = ls.isocalendar()
            week_done = today.isocalendar()[:2] != iso[:2] or today.weekday() >= 4 and now.time() >= EOD_AFTER
            if week_done:
                run_job(app, "weekly_report", f"{iso.year}-W{iso.week:02d}", lambda: str(weekly_report(app, ls)), rep)
        if now.time() >= EOD_AFTER:
            run_job(app, "backup", today.isoformat(), lambda: str(backup(app.db.conn, app.settings.backups_dir)), rep)
    return rep


def _inbox_has_files(app: App) -> bool:
    return any(p.is_file() and not p.name.startswith(".")
               for sub in ("prices", "stockify", "news") if (app.settings.inbox / sub).exists()
               for p in (app.settings.inbox / sub).iterdir())


def status(app: App) -> dict:
    hb = app.db.one("SELECT at, detail FROM heartbeats WHERE name='scheduler'")
    return {
        "last_heartbeat": hb["at"] if hb else None,
        "last_eod": app.db.scalar("SELECT MAX(period) FROM job_runs WHERE job_name='eod' AND status='OK'"),
        "failed": [dict(r) for r in app.db.all("SELECT job_key, finished_at FROM job_runs WHERE status='FAILED' ORDER BY finished_at DESC LIMIT 10")],
        "recent": [dict(r) for r in app.db.all("SELECT job_key, status, finished_at FROM job_runs ORDER BY started_at DESC LIMIT 15")],
    }
