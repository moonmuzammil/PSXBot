from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from psx_agent.core.clock import Clock
from psx_agent.core.context import App
from psx_agent.market.calendar import ensure_default_calendar


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App.open(tmp_path / "home", clock=Clock(datetime(2026, 12, 11, 6, 0, tzinfo=UTC)))
    ensure_default_calendar(a.db)
    yield a
    a.close()


@pytest.fixture
def demo_app(app: App) -> App:
    from psx_agent.fixtures import load_into

    load_into(app, sessions=320)
    return app


def write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text)
    return p
