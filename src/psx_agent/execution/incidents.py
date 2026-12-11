from __future__ import annotations

from ..core.clock import now_iso
from ..core.ids import new_id
from ..memory.db import Database


def open_incident(db: Database, severity: str, kind: str, detail: str) -> str:
    iid = new_id("INC")
    db.execute("INSERT INTO incidents(incident_id, severity, kind, detail, at) VALUES (?,?,?,?,?)", (iid, severity, kind, detail, now_iso()))
    return iid


def resolve_incident(db: Database, incident_id: str, resolution: str) -> None:
    db.execute("UPDATE incidents SET resolved_at=?, resolution=? WHERE incident_id=?", (now_iso(), resolution, incident_id))
