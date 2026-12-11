"""Stockify inbox: manual paste, WhatsApp chat export (.txt) or CSV (spec §4.3).

No WhatsApp automation and no network access. Messages come from the owner (paste or export) or from the
read-only WhatsApp Desktop reader in whatsapp_desktop.py.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ...core.clock import PKT, now_iso
from ...core.context import App
from ...core.ids import new_id, sha256_text
from ..raw import log_issue, store_raw
from ..sources import require_enabled
from .lifecycle import apply_call, apply_update
from .news import tag_news
from .parser import clean_text, parse_message

CHANNEL_SOURCE = {"GROUP": "stockify_group", "NEWS_CHANNEL": "stockify_news"}

# Android: "11/12/2026, 9:41 am - Name: text"  | iOS: "[11/12/2026, 09:41:23] Name: text"
_ANDROID = re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*([apAP]\.?[mM]\.?)?\s+-\s+([^:]+?):\s(.*)$")
_IOS = re.compile(r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),?\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*([apAP]\.?[mM]\.?)?\]\s+([^:]+?):\s(.*)$")


@dataclass
class InboxResult:
    messages: int = 0
    duplicates: int = 0
    calls_new: int = 0
    calls_reposted: int = 0
    calls_revised: int = 0
    updates: int = 0
    orphan_updates: int = 0
    news: int = 0
    other: int = 0
    flagged: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"{self.messages} messages ({self.duplicates} already seen): {self.calls_new} new calls, "
                f"{self.calls_reposted} reposts, {self.calls_revised} revisions, {self.updates} updates "
                f"({self.orphan_updates} unmatched), {self.news} news, {self.other} other")


def _parse_dt(d: str, t: str, ampm: str | None, date_order: str) -> datetime:
    parts = [int(x) for x in d.split("/")]
    day, month = (parts[0], parts[1]) if date_order == "dmy" else (parts[1], parts[0])
    year = parts[2] + 2000 if parts[2] < 100 else parts[2]
    hms = [int(x) for x in t.split(":")] + [0]
    h = hms[0]
    if ampm:
        a = ampm.lower().replace(".", "")
        h = h % 12 + (12 if a == "pm" else 0)
    return datetime(year, month, day, h, hms[1], hms[2], tzinfo=PKT)


def split_whatsapp_export(text: str, date_order: str = "dmy") -> list[tuple[datetime | None, str | None, str]]:
    out: list[list] = []
    for line in text.splitlines():
        line = line.replace("\u200e", "").replace("\u200f", "").replace("\u202f", " ").replace("\u00a0", " ")
        m = _ANDROID.match(line) or _IOS.match(line)
        if m:
            try:
                dt = _parse_dt(m.group(1), m.group(2), m.group(3), date_order)
            except ValueError:
                dt = None
            out.append([dt, m.group(4).strip(), m.group(5)])
        elif out:
            out[-1][2] += "\n" + line
        elif line.strip():
            out.append([None, None, line])
    return [(a, b, c) for a, b, c in out if c.strip() and "<Media omitted>" not in c and "Messages and calls are end-to-end" not in c]


def ingest_message(app: App, text: str, channel: str = "GROUP", posted_at: datetime | None = None,
                   sender: str | None = None, event_id: str | None = None, result: InboxResult | None = None) -> InboxResult:
    res = result or InboxResult()
    db = app.db
    source_id = CHANNEL_SOURCE.get(channel, "stockify_group")
    require_enabled(db, source_id)
    text = clean_text(text).strip()
    if not text:
        return res
    res.messages += 1
    posted_iso = posted_at.isoformat() if posted_at else None
    h = sha256_text(json.dumps([channel, posted_iso, sender, text]))
    if db.scalar("SELECT 1 FROM stockify_messages WHERE content_hash=?", (h,)):
        res.duplicates += 1
        return res
    known = {r[0] for r in db.all("SELECT symbol FROM instruments")}
    pc = parse_message(text, known)
    if channel == "NEWS_CHANNEL" and pc.kind == "CALL":
        pc.flags.append("CALL_IN_NEWS_CHANNEL")
    msg_id = new_id("MSG")
    with db.tx():
        db.execute(
            "INSERT INTO stockify_messages(msg_id, event_id, content_hash, channel, sender, posted_at, received_at, raw_text, classified_as, parse_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (msg_id, event_id, h, channel, sender, posted_iso, now_iso(), text, pc.kind, json.dumps(pc.to_dict())),
        )
        published: date = (posted_at.astimezone(PKT).date() if posted_at else app.clock.today_pkt())
        if "SUSPICIOUS_INSTRUCTIONS" in pc.flags:
            res.flagged.append(f"{msg_id}: message contains instruction-like text; stored as data only")
            log_issue(db, event_id, "WARN", "SUSPICIOUS_MESSAGE", "instruction-like text in Stockify message (ignored)")
        if pc.kind == "CALL" and pc.symbol and pc.side:
            sid, kind = apply_call(db, source_id, msg_id, pc, published, pc.symbol in known)
            if kind == "NEW":
                res.calls_new += 1
            elif kind == "REPOST":
                res.calls_reposted += 1
            else:
                res.calls_revised += 1
        elif pc.kind == "CALL_UPDATE":
            sid, kind = apply_update(db, msg_id, pc, published)
            if sid is None:
                res.orphan_updates += 1
                log_issue(db, event_id, "INFO", "ORPHAN_UPDATE", f"update for {pc.symbol} with no open call", pc.symbol)
            else:
                res.updates += 1
        elif pc.kind == "NEWS" or (pc.kind == "CALL" and not (pc.symbol and pc.side)):
            tags = tag_news(text)
            sectors = sorted({r[0] for r in db.all(
                f"SELECT DISTINCT sector FROM instruments WHERE sector IS NOT NULL AND symbol IN ({','.join('?' * len(pc.symbols))})",
                pc.symbols)}) if pc.symbols else []
            db.execute(
                "INSERT INTO news_items(news_id, msg_id, headline, symbols_json, sectors_json, category, materiality, sentiment, verified,"
                " is_rumour, published_at, recorded_at) VALUES (?,?,?,?,?,?,?,?,0,?,?,?)",
                (new_id("NEWS"), msg_id, tags.headline, json.dumps(pc.symbols), json.dumps(sectors), tags.category, tags.materiality,
                 tags.sentiment, int(tags.is_rumour), posted_iso or published.isoformat(), now_iso()),
            )
            res.news += 1
        else:
            res.other += 1
        from ...memory.search import index_text

        index_text(db, "stockify", msg_id, pc.symbol, published.isoformat(), f"Stockify {channel.lower()} message", text)
    return res


def ingest_file(app: App, path: Path, channel: str = "GROUP", date_order: str = "dmy") -> InboxResult:
    data = path.read_bytes()
    text = data.decode("utf-8-sig", errors="replace")
    source_id = CHANNEL_SOURCE.get(channel, "stockify_group")
    with app.db.tx():
        ev = store_raw(app.db, app.settings.raw_dir, source_id, "stockify_export", data, path.name)
    res = InboxResult()
    if path.suffix.lower() == ".csv":
        for row in csv.DictReader(io.StringIO(text)):
            g = {k.lower().strip(): (v or "") for k, v in row.items()}
            dt = datetime.fromisoformat(g["posted_at"]).replace(tzinfo=PKT) if g.get("posted_at") else None
            ingest_message(app, g.get("text", ""), channel, dt, g.get("sender") or None, ev.event_id, res)
    else:
        for dt, sender, body in split_whatsapp_export(text, date_order):
            ingest_message(app, body, channel, dt, sender, ev.event_id, res)
    return res
