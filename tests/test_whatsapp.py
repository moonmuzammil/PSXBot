from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from wa_fixture import add_msg, make_db

from psx_agent.ingestion.sources import enable_source
from psx_agent.ingestion.stockify.importer import split_whatsapp_export
from psx_agent.ingestion.stockify.whatsapp_desktop import WhatsAppUnavailable, poll


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


@pytest.fixture
def wa(demo_app, tmp_path):
    src = tmp_path / "wa" / "ChatStorage.sqlite"
    src.parent.mkdir()
    conn = make_db(src)
    raw = dict(demo_app.settings.raw)
    raw["whatsapp"] = {"enabled": True, "db_path": str(src), "group_chats": ["stockify premium"], "news_chats": [], "backfill_days": 30}
    import dataclasses

    demo_app.settings = dataclasses.replace(demo_app.settings, raw=raw)
    enable_source(demo_app.db, "stockify_group", "my own group membership, read locally")
    yield demo_app, src, conn
    conn.close()


def test_reads_only_configured_chat_and_dedups(wa):
    app, src, conn = wa
    now = datetime.now(UTC)
    add_msg(conn, 1, now - timedelta(days=60), "Buy FX_CEMA at 50 SL 45 TP 60")       # older than backfill window
    add_msg(conn, 1, now - timedelta(hours=3), "Buy FX_TECHA at 100-102 TP 110 SL 95")
    add_msg(conn, 1, now - timedelta(hours=2), "thanks!", from_me=1)                  # owner's own message
    add_msg(conn, 2, now - timedelta(hours=2), "Buy FX_BANKB at 10 SL 9 TP 12")       # other chat: never read
    add_msg(conn, 1, now - timedelta(hours=1), None)                                   # media without text
    before = [_sha(src), _sha(src.with_name(src.name + "-wal"))]
    r = poll(app)
    assert r.chats["stockify premium"].calls_new == 1
    db = app.db
    assert db.scalar("SELECT COUNT(*) FROM stockify_messages") == 1
    assert db.scalar("SELECT sender FROM stockify_messages") == "Stockify Admin"
    assert db.scalar("SELECT COUNT(*) FROM signals WHERE symbol='FX_BANKB'") == 0
    assert db.scalar("SELECT COUNT(*) FROM source_events WHERE kind='whatsapp_desktop'") == 1
    # WhatsApp's files are never modified
    assert [_sha(src), _sha(src.with_name(src.name + "-wal"))] == before
    # unchanged database: skipped; forced re-read: nothing new
    assert poll(app).skipped_unchanged
    assert poll(app, force=True).chats["stockify premium"].messages == 0
    # a new message arrives (in the WAL, not yet checkpointed) and is picked up
    add_msg(conn, 1, now, "FX_TECHA target 1 achieved")
    r2 = poll(app)
    assert r2.chats["stockify premium"].updates == 1
    assert db.scalar("SELECT COUNT(*) FROM stockify_messages") == 2


def test_calls_stay_advisory(wa):
    from psx_agent.ingestion.stockify.policy import trade_eligibility

    app, _, conn = wa
    add_msg(conn, 1, datetime.now(UTC), "Short FX_TECHA at 100 SL 105 TP 90")
    poll(app)
    sid = app.db.scalar("SELECT signal_id FROM signals")
    assert not trade_eligibility(app.db, sid).tradeable  # shorts are research-only, as with pasted messages


def test_reinstall_resets_cursor_without_duplicates(wa):
    app, src, conn = wa
    when = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    add_msg(conn, 1, when, "Buy FX_TECHA at 100 SL 95 TP 110")
    poll(app)
    conn.execute("DELETE FROM ZWAMESSAGE")
    conn.execute("DELETE FROM sqlite_sequence") if conn.execute(
        "SELECT name FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else None
    app.db.set_state("whatsapp:last_pk:stockify premium", 500)
    add_msg(conn, 1, when, "Buy FX_TECHA at 100 SL 95 TP 110")  # same message, new row id after a resync
    r = poll(app, force=True)
    assert r.chats["stockify premium"].duplicates == 1
    assert app.db.scalar("SELECT COUNT(*) FROM stockify_messages") == 1


def test_missing_chat_db_and_schema_change(wa, tmp_path):
    import dataclasses

    app, src, conn = wa
    raw = dict(app.settings.raw)
    raw["whatsapp"] = dict(raw["whatsapp"]) | {"group_chats": ["Nope"]}
    app.settings = dataclasses.replace(app.settings, raw=raw)
    assert poll(app, force=True).missing_chats == ["Nope"]
    raw["whatsapp"] = dict(raw["whatsapp"]) | {"db_path": str(tmp_path / "absent.sqlite")}
    app.settings = dataclasses.replace(app.settings, raw=raw)
    with pytest.raises(WhatsAppUnavailable, match="not found"):
        poll(app, force=True)
    bad = tmp_path / "bad.sqlite"
    import sqlite3

    b = sqlite3.connect(bad)
    b.executescript("CREATE TABLE ZWAMESSAGE (Z_PK INTEGER); CREATE TABLE ZWACHATSESSION (Z_PK INTEGER, ZPARTNERNAME TEXT);"
                    " CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER);")
    b.close()
    raw["whatsapp"] = dict(raw["whatsapp"]) | {"db_path": str(bad)}
    app.settings = dataclasses.replace(app.settings, raw=raw)
    with pytest.raises(WhatsAppUnavailable, match="layout changed"):
        poll(app, force=True)


def test_scheduler_polls_in_market_hours_and_reports_failures(wa):
    import dataclasses

    from psx_agent.core.clock import PKT
    from psx_agent.scheduler.jobs import tick

    app, src, conn = wa
    add_msg(conn, 1, datetime.now(UTC), "Buy FX_TECHA at 100 SL 95 TP 110")
    thu = datetime(2026, 12, 10, 11, 0, tzinfo=PKT)  # a Thursday, market hours
    r = tick(app, thu)
    assert any(n.startswith("WhatsApp:") for n in r.notes)
    assert app.db.scalar("SELECT COUNT(*) FROM stockify_messages") == 1
    assert not any(n.startswith("WhatsApp") for n in tick(app, thu + timedelta(minutes=2)).notes)  # too soon
    raw = dict(app.settings.raw)
    raw["whatsapp"] = dict(raw["whatsapp"]) | {"db_path": str(src.parent / "gone.sqlite")}
    app.settings = dataclasses.replace(app.settings, raw=raw)
    tick(app, thu + timedelta(minutes=6))
    tick(app, thu + timedelta(minutes=12))
    assert app.db.scalar("SELECT COUNT(*) FROM incidents WHERE kind='WHATSAPP_READ_FAILED'") == 1  # one, not one per poll


def test_disabled_by_default(demo_app):
    from psx_agent.ingestion.stockify.whatsapp_desktop import settings_of

    assert settings_of(demo_app)["enabled"] is False


def test_export_fallback_formats():
    ios = "[11/12/2026, 9:41:23 AM] Stockify Admin: Buy FX_TECHA at 100 SL 95 TP 110\n[11/12/2026, 9:45:00 AM] Ali: ok"
    android = "11/12/26, 21:41 - Stockify Admin: Buy FX_TECHA at 100\nSL 95 TP 110\n11/12/26, 21:42 - Ali: <Media omitted>"
    a = split_whatsapp_export(ios)
    assert len(a) == 2 and a[0][1] == "Stockify Admin" and a[0][0].hour == 9 and a[0][0].day == 11
    b = split_whatsapp_export(android)
    assert len(b) == 1 and "SL 95" in b[0][2] and b[0][0].hour == 21
