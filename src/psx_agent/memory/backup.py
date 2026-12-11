"""Consistent SQLite backups and verified restore (spec §8.1)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backup(db_conn: sqlite3.Connection, dest_dir: Path, keep: int = 14) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    out = dest_dir / f"psx_agent-{stamp}.db"
    dst = sqlite3.connect(out)
    with dst:
        db_conn.backup(dst)  # online, transactionally consistent snapshot
    dst.close()
    manifest = {"file": out.name, "sha256": _sha(out), "created_utc": stamp, "integrity": integrity(out)}
    (dest_dir / f"{out.name}.json").write_text(json.dumps(manifest, indent=2))
    backups = sorted(dest_dir.glob("psx_agent-*.db"))
    for old in backups[:-keep]:
        old.unlink(missing_ok=True)
        Path(str(old) + ".json").unlink(missing_ok=True)
    return out


def integrity(path: Path) -> str:
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        c.close()


def verify(path: Path) -> dict:
    m = Path(str(path) + ".json")
    manifest = json.loads(m.read_text()) if m.exists() else {}
    ok_hash = manifest.get("sha256") == _sha(path) if manifest else None
    return {"integrity": integrity(path), "sha256_matches_manifest": ok_hash}


def restore(backup_path: Path, db_path: Path) -> dict:
    """Restore after verifying the backup. The current database is kept aside, never deleted."""
    v = verify(backup_path)
    if v["integrity"] != "ok" or v["sha256_matches_manifest"] is False:
        raise ValueError(f"backup failed verification: {v}")
    aside = None
    if db_path.exists():
        aside = db_path.with_name(db_path.name + f".before-restore-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}")
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(aside)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        for suffix in ("-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup_path, db_path)
    return {"restored_from": str(backup_path), "previous_saved_as": str(aside) if aside else None, **v}
