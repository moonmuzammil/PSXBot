"""Stockify call lifecycle and revisions (spec §4.3). Each change is a new revision; history is never overwritten."""

from __future__ import annotations

import json
from datetime import date, timedelta

from ...core.clock import now_iso
from ...core.ids import new_id
from ...memory.db import Database
from .parser import ParsedCall

OPEN_STATES = ("PENDING_REVIEW", "ACTIVE")
TERMINAL_STATES = ("TARGET_HIT", "STOPPED", "EXPIRED", "CANCELLED", "CLOSED", "INVALIDATED")
DEFAULT_HORIZON_SESSIONS = 20
AUTO_ACCEPT_MIN_CONFIDENCE = 80
REPOST_WINDOW_DAYS = 10


def _expiry(published: date, sessions: int) -> date:
    return published + timedelta(days=int(sessions * 7 / 5) + 1)


def current(db: Database, signal_id: str) -> dict:
    s = db.one("SELECT * FROM signals WHERE signal_id=?", (signal_id,))
    r = db.one("SELECT * FROM signal_revisions WHERE signal_id=? AND rev_no=?", (signal_id, s["current_rev"]))
    out = dict(s)
    out.update({k: r[k] for k in ("entry_low", "entry_high", "stop", "horizon_sessions", "expiry_date",
                                   "extraction_confidence", "change_kind", "notes")})
    out["targets"] = json.loads(r["targets_json"])
    out["field_confidence"] = json.loads(r["field_confidence_json"])
    return out


def add_revision(db: Database, signal_id: str, change_kind: str, state: str, msg_id: str | None = None,
                 edited_by_owner: bool = False, notes: str | None = None, **fields) -> int:
    cur = current(db, signal_id)
    vals = {k: fields.get(k, cur[k]) for k in ("entry_low", "entry_high", "stop", "horizon_sessions", "expiry_date")}
    targets = fields.get("targets", cur["targets"])
    fc = dict(cur["field_confidence"])
    fc.update(fields.get("field_confidence", {}))
    conf = fields.get("extraction_confidence", cur["extraction_confidence"])
    rev_no = cur["current_rev"] + 1
    db.execute(
        "INSERT INTO signal_revisions(rev_id, signal_id, rev_no, msg_id, change_kind, state, entry_low, entry_high, targets_json, stop,"
        " horizon_sessions, expiry_date, field_confidence_json, extraction_confidence, edited_by_owner, notes, recorded_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_id("REV"), signal_id, rev_no, msg_id, change_kind, state, vals["entry_low"], vals["entry_high"], json.dumps(targets),
         vals["stop"], vals["horizon_sessions"], vals["expiry_date"], json.dumps(fc), conf, int(edited_by_owner), notes, now_iso()),
    )
    confirmed = 1 if edited_by_owner else cur["confirmed"]
    db.execute("UPDATE signals SET state=?, current_rev=?, confirmed=?, updated_at=? WHERE signal_id=?",
               (state, rev_no, confirmed, now_iso(), signal_id))
    return rev_no


def create_signal(db: Database, source_id: str, msg_id: str, pc: ParsedCall, published: date, known_symbol: bool) -> str:
    sid = new_id("SIG")
    horizon = pc.horizon_sessions or DEFAULT_HORIZON_SESSIONS
    notes = [] if pc.horizon_sessions else [f"horizon not stated; assumed {DEFAULT_HORIZON_SESSIONS} sessions"]
    auto = (
        pc.overall_confidence >= AUTO_ACCEPT_MIN_CONFIDENCE and known_symbol and not pc.flags
        and pc.entry_low is not None and pc.stop is not None
    )
    state = "ACTIVE" if auto else "PENDING_REVIEW"
    if pc.side == "SHORT":
        notes.append("short call: stored as bearish research only, never a trade (spec §4.3)")
    now = now_iso()
    db.execute(
        "INSERT INTO signals(signal_id, source_id, symbol, side, state, current_rev, confirmed, first_msg_id, published_at, created_at, updated_at)"
        " VALUES (?,?,?,?,?,1,?,?,?,?,?)",
        (sid, source_id, pc.symbol, pc.side, state, int(auto), msg_id, published.isoformat(), now, now),
    )
    db.execute(
        "INSERT INTO signal_revisions(rev_id, signal_id, rev_no, msg_id, change_kind, state, entry_low, entry_high, targets_json, stop,"
        " horizon_sessions, expiry_date, field_confidence_json, extraction_confidence, notes, recorded_at)"
        " VALUES (?,?,1,?,'NEW',?,?,?,?,?,?,?,?,?,?,?)",
        (new_id("REV"), sid, msg_id, state, pc.entry_low, pc.entry_high, json.dumps(pc.targets), pc.stop, horizon,
         _expiry(published, horizon).isoformat(), json.dumps(pc.confidence), pc.overall_confidence,
         "; ".join(notes + pc.flags) or None, now),
    )
    return sid


def find_open_signal(db: Database, symbol: str, side: str | None, published: date) -> str | None:
    q = "SELECT signal_id FROM signals WHERE symbol=? AND state IN ('PENDING_REVIEW','ACTIVE') AND published_at >= ?"
    p: list = [symbol, (published - timedelta(days=REPOST_WINDOW_DAYS)).isoformat()]
    if side:
        q += " AND side=?"
        p.append(side)
    r = db.one(q + " ORDER BY published_at DESC, created_at DESC LIMIT 1", p)
    return r["signal_id"] if r else None


def apply_call(db: Database, source_id: str, msg_id: str, pc: ParsedCall, published: date, known_symbol: bool) -> tuple[str, str]:
    """New call, or repost/revision of an open one with the same symbol and side. Returns (signal_id, change_kind)."""
    existing = find_open_signal(db, pc.symbol, pc.side, published) if pc.symbol else None
    if existing:
        cur = current(db, existing)
        same = (cur["entry_low"], cur["entry_high"], cur["stop"], cur["targets"]) == (pc.entry_low, pc.entry_high, pc.stop, pc.targets)
        if same:
            add_revision(db, existing, "REPOST", cur["state"], msg_id, notes="same call posted again")
            return existing, "REPOST"
        fields = {k: v for k, v in (("entry_low", pc.entry_low), ("entry_high", pc.entry_high), ("stop", pc.stop)) if v is not None}
        if pc.targets:
            fields["targets"] = pc.targets
        state = "PENDING_REVIEW"  # changed levels need a fresh look
        add_revision(db, existing, "REVISED", state, msg_id, field_confidence=pc.confidence,
                     extraction_confidence=pc.overall_confidence, notes="levels changed by a later message", **fields)
        return existing, "REVISED"
    return create_signal(db, source_id, msg_id, pc, published, known_symbol), "NEW"


def apply_update(db: Database, msg_id: str, pc: ParsedCall, published: date) -> tuple[str | None, str]:
    sid = find_open_signal(db, pc.symbol, None, published + timedelta(days=0)) if pc.symbol else None
    if sid is None and pc.symbol:
        r = db.one("SELECT signal_id FROM signals WHERE symbol=? AND state IN ('PENDING_REVIEW','ACTIVE') ORDER BY published_at DESC LIMIT 1",
                   (pc.symbol,))
        sid = r["signal_id"] if r else None
    if sid is None:
        return None, "ORPHAN_UPDATE"
    cur = current(db, sid)
    kind = pc.update_kind or "REVISED"
    if kind == "REVISED":
        fields = {}
        if pc.stop is not None:
            fields["stop"] = pc.stop
        if pc.targets:
            fields["targets"] = pc.targets
        if pc.entry_low is not None:
            fields["entry_low"], fields["entry_high"] = pc.entry_low, pc.entry_high
        add_revision(db, sid, "REVISED", cur["state"], msg_id, notes="revision posted by source", **fields)
    else:
        add_revision(db, sid, "SOURCE_" + kind, kind, msg_id, notes=f"source reported {kind.lower().replace('_', ' ')}")
    return sid, kind


def confirm(db: Database, signal_id: str, **edits) -> None:
    """Owner confirms (optionally correcting) a call; required before it can become a trade candidate."""
    cur = current(db, signal_id)
    if cur["state"] in TERMINAL_STATES:
        raise ValueError(f"signal is {cur['state']}; cannot confirm")
    fields = {k: v for k, v in edits.items() if v is not None}
    fc = {"symbol": 100, "side": 100, "entry": 100, "stop": 100, "targets": 100}
    add_revision(db, signal_id, "OWNER_CONFIRMED", "ACTIVE", edited_by_owner=True, field_confidence=fc,
                 extraction_confidence=100, notes="confirmed by owner", **fields)


def cancel(db: Database, signal_id: str, reason: str) -> None:
    add_revision(db, signal_id, "OWNER_CANCELLED", "CANCELLED", edited_by_owner=True, notes=reason)


def refresh_states(db: Database, as_of: date) -> dict[str, int]:
    """Expire stale calls and record market-observed target/stop touches (daily bars, conservative)."""
    stats = {"expired": 0, "target_hit": 0, "stopped": 0, "ambiguous": 0}
    for s in db.all("SELECT signal_id FROM signals WHERE state IN ('PENDING_REVIEW','ACTIVE')"):
        cur = current(db, s["signal_id"])
        pub = cur["published_at"]
        if cur["side"] == "LONG" and cur["state"] == "ACTIVE" and cur["entry_high"] and cur["stop"]:
            bars = db.all("SELECT session_date, high, low FROM market_bars WHERE symbol=? AND session_date > ? AND session_date <= ?"
                          " AND session_date <= ? ORDER BY session_date", (cur["symbol"], pub, as_of.isoformat(), cur["expiry_date"]))
            triggered = False
            done = False
            for b in bars:
                if not triggered and b["low"] <= cur["entry_high"]:
                    triggered = True
                if not triggered:
                    continue
                hit_stop = b["low"] <= cur["stop"]
                hit_tgt = bool(cur["targets"]) and b["high"] >= cur["targets"][0]
                if hit_stop and hit_tgt:
                    add_revision(db, s["signal_id"], "MARKET_OBSERVED", "STOPPED",
                                 notes=f"{b['session_date']}: stop and target both inside the bar; order unknown, treated as stop")
                    stats["ambiguous"] += 1
                    done = True
                elif hit_stop:
                    add_revision(db, s["signal_id"], "MARKET_OBSERVED", "STOPPED", notes=f"{b['session_date']}: low reached stop")
                    stats["stopped"] += 1
                    done = True
                elif hit_tgt:
                    add_revision(db, s["signal_id"], "MARKET_OBSERVED", "TARGET_HIT", notes=f"{b['session_date']}: high reached first target")
                    stats["target_hit"] += 1
                    done = True
                if done:
                    break
            if done:
                continue
        if cur["expiry_date"] and cur["expiry_date"] < as_of.isoformat():
            add_revision(db, s["signal_id"], "EXPIRED", "EXPIRED", notes=f"past expiry {cur['expiry_date']}")
            stats["expired"] += 1
    return stats
