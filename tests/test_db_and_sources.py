import sqlite3

import pytest

from psx_agent.ingestion.importers import import_bars_file
from psx_agent.ingestion.sources import SourceNotEnabled, enable_source
from psx_agent.memory.db import Database

from .conftest import write


def test_migrations_idempotent(tmp_path):
    db = Database(tmp_path / "a.db")
    assert db.migrate()
    assert db.migrate() == []
    assert db.schema_version() >= 6


def test_foreign_keys_enforced(app):
    with pytest.raises(sqlite3.IntegrityError):
        app.db.execute(
            "INSERT INTO market_bars(symbol, session_date, open, high, low, close, volume, ingested_at) VALUES ('NOPE','2026-01-01',1,1,1,1,1,'x')"
        )


def test_transaction_rolls_back(app):
    with pytest.raises(RuntimeError):
        with app.db.tx():
            app.db.set_state("k", 1)
            raise RuntimeError
    assert app.db.get_state("k") is None


def test_source_needs_entitlement_note(app):
    with pytest.raises(ValueError):
        enable_source(app.db, "owner_psx_prices", "  ")


def test_import_from_disabled_source_refused(app, tmp_path):
    p = write(tmp_path, "p.csv", "date,symbol,open,high,low,close,volume\n2026-12-01,ABC,10,11,9,10.5,100\n")
    with pytest.raises(SourceNotEnabled):
        import_bars_file(app, p)
    enable_source(app.db, "owner_psx_prices", "Downloaded by me from PSX DPS for personal use")
    rep = import_bars_file(app, p)
    assert rep.stats["inserted"] == 1
    assert app.db.scalar("SELECT is_synthetic FROM instruments WHERE symbol='ABC'") == 0
