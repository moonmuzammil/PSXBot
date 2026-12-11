"""Execution adapter interface with explicit capabilities (spec §11.2).

There is deliberately NO live broker adapter in this codebase. get_adapter() refuses live modes.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.modes import LIVE_MODES, LiveTradingDisabled, Mode


@dataclass(frozen=True)
class Capabilities:
    name: str
    submits_to_market: bool
    simulated_fills: bool
    needs_owner_fill_entry: bool
    supports_cancel: bool
    native_stop_orders: bool


PAPER_CAPS = Capabilities("paper", submits_to_market=False, simulated_fills=True, needs_owner_fill_entry=False,
                          supports_cancel=True, native_stop_orders=False)
MANUAL_CAPS = Capabilities("manual-ticket", submits_to_market=False, simulated_fills=False, needs_owner_fill_entry=True,
                           supports_cancel=True, native_stop_orders=False)


def get_adapter_caps(mode: Mode) -> Capabilities:
    if mode in LIVE_MODES:
        raise LiveTradingDisabled("no live execution adapter exists in this build")
    if mode is Mode.MANUAL:
        return MANUAL_CAPS
    if mode is Mode.PAPER:
        return PAPER_CAPS
    raise PermissionError(f"mode {mode} does not create orders")
