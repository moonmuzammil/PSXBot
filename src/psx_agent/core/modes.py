"""Operating modes (spec §11.1). Live modes exist only as names; they can never be activated."""

from __future__ import annotations

from enum import StrEnum


class Mode(StrEnum):
    RESEARCH_ONLY = "RESEARCH_ONLY"
    PAPER = "PAPER"
    MANUAL = "MANUAL"
    LIVE_APPROVAL = "LIVE_APPROVAL"
    LIVE_BOUNDED = "LIVE_BOUNDED"
    HALTED = "HALTED"


LIVE_MODES = frozenset({Mode.LIVE_APPROVAL, Mode.LIVE_BOUNDED})
ALLOWED_MODES = frozenset({Mode.RESEARCH_ONLY, Mode.PAPER, Mode.MANUAL})


class LiveTradingDisabled(RuntimeError):
    """Raised whenever anything tries to enter a live mode. MVP has no live transport."""


def parse_mode(value: str) -> Mode:
    mode = Mode(value.strip().upper())
    if mode in LIVE_MODES:
        raise LiveTradingDisabled(
            f"{mode} is not available: live execution is not implemented in this build "
            "(see spec §16 live activation checklist)."
        )
    if mode is Mode.HALTED:
        raise ValueError("HALTED is entered via the kill switch, not configuration")
    return mode
