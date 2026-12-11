"""Application context: settings + database + clock, created once per process."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..memory.db import Database
from .clock import Clock, now_iso
from .config import Settings, load_settings


@dataclass
class App:
    settings: Settings
    db: Database
    clock: Clock = field(default_factory=Clock)

    @classmethod
    def open(cls, home: Path | None = None, clock: Clock | None = None, overrides: dict | None = None) -> App:
        settings = load_settings(home, overrides)
        for d in (settings.home, settings.inbox, settings.raw_dir, settings.reports_dir, settings.backups_dir):
            d.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path)
        db.migrate()
        app = cls(settings=settings, db=db, clock=clock or Clock())
        app.record_policies()
        from ..ingestion.sources import ensure_builtin_sources

        ensure_builtin_sources(db)
        return app

    def record_policies(self) -> None:
        """Snapshot the effective risk policy and fee schedule (append-only, by content hash)."""
        for kind, obj, version in (
            ("risk", asdict(self.settings.risk), self.settings.risk.version),
            ("fees", {k: str(v) for k, v in asdict(self.settings.fees).items()}, "fees-" + self.settings.fees.source),
        ):
            content = json.dumps(obj, sort_keys=True, default=str)
            h = hashlib.sha256(content.encode()).hexdigest()
            self.db.execute(
                "INSERT OR IGNORE INTO policy_versions(version, kind, content_json, content_hash, recorded_at) VALUES (?,?,?,?,?)",
                (version, kind, content, h, now_iso()),
            )

    def close(self) -> None:
        self.db.close()
