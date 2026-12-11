"""Configuration: packaged safe defaults + optional owner overrides in <home>/config.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any

from .modes import Mode, parse_mode
from .money import to_paisa


def _load_default(name: str) -> dict[str, Any]:
    return tomllib.loads(resources.files("psx_agent.defaults").joinpath(name).read_text("utf-8"))


def _deep_merge(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def default_home() -> Path:
    env = os.environ.get("PSX_AGENT_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.cwd() / "local_data").resolve()


@dataclass(frozen=True)
class RiskPolicy:
    version: str
    trade_risk_bps: int
    daily_loss_halt_bps: int
    weekly_loss_halt_bps: int
    drawdown_halt_bps: int
    max_stock_exposure_bps: int
    max_sector_exposure_bps: int
    min_cash_reserve_bps: int
    min_reward_risk_x100: int
    max_open_risk_bps: int
    max_orders_per_day: int
    max_data_age_sessions: int
    allow_averaging_down: bool = False
    allow_short: bool = False
    allow_margin: bool = False
    allow_intraday_round_trip: bool = False
    require_verified_shariah: bool = True
    approved_for_live: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> RiskPolicy:
        rules = d.get("rules", {})
        p = cls(version=d["version"], **d["limits"], **rules, approved_for_live=bool(d.get("approved_for_live")))
        # Hard invariants that no config can relax in this build.
        if p.allow_short or p.allow_margin:
            raise ValueError("short selling and margin are prohibited (spec §3.3, §7.1)")
        if p.approved_for_live:
            raise ValueError("live approval cannot be set in this build")
        return p


@dataclass(frozen=True)
class FeeSchedule:
    verified: bool
    source: str
    commission_rate: Decimal
    commission_min_per_share: int  # paisa
    commission_min_per_trade: int  # paisa
    sales_tax_on_commission: Decimal
    cdc_rate: Decimal
    exchange_levy_rate: Decimal
    slippage_bps: int
    cgt_rate_estimate: Decimal

    @classmethod
    def from_dict(cls, d: dict) -> FeeSchedule:
        return cls(
            verified=bool(d["verified"]),
            source=str(d.get("source", "")),
            commission_rate=Decimal(d["commission_rate"]),
            commission_min_per_share=to_paisa(d["commission_min_per_share_pkr"]),
            commission_min_per_trade=to_paisa(d["commission_min_per_trade_pkr"]),
            sales_tax_on_commission=Decimal(d["sales_tax_on_commission"]),
            cdc_rate=Decimal(d["cdc_rate"]),
            exchange_levy_rate=Decimal(d["exchange_levy_rate"]),
            slippage_bps=int(d["slippage_bps"]),
            cgt_rate_estimate=Decimal(d["cgt_rate_estimate"]),
        )

    def stressed(self, factor: Decimal) -> FeeSchedule:
        return FeeSchedule(
            verified=self.verified,
            source=f"{self.source} x{factor}",
            commission_rate=self.commission_rate * factor,
            commission_min_per_share=int(self.commission_min_per_share * factor),
            commission_min_per_trade=int(self.commission_min_per_trade * factor),
            sales_tax_on_commission=self.sales_tax_on_commission,
            cdc_rate=self.cdc_rate * factor,
            exchange_levy_rate=self.exchange_levy_rate * factor,
            slippage_bps=int(self.slippage_bps * factor),
            cgt_rate_estimate=self.cgt_rate_estimate,
        )


@dataclass(frozen=True)
class Settings:
    home: Path
    mode: Mode
    raw: dict = field(repr=False)
    risk: RiskPolicy = field(repr=False)
    fees: FeeSchedule = field(repr=False)

    @property
    def db_path(self) -> Path:
        return self.home / "psx_agent.db"

    @property
    def inbox(self) -> Path:
        return self.home / "inbox"

    @property
    def raw_dir(self) -> Path:
        return self.home / "raw"

    @property
    def reports_dir(self) -> Path:
        return self.home / "reports"

    @property
    def backups_dir(self) -> Path:
        return self.home / "backups"

    @property
    def lock_path(self) -> Path:
        return self.home / "psx_agent.lock"

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.raw.get(section, {}).get(key, default)

    @property
    def initial_capital(self) -> int:
        return to_paisa(self.raw["portfolio"]["initial_capital_pkr"])

    @property
    def settlement_days(self) -> int:
        return int(self.raw["portfolio"]["settlement_days"])

    @property
    def lot_size_default(self) -> int:
        return int(self.raw["portfolio"]["lot_size_default"])


def load_settings(home: Path | None = None, overrides: dict | None = None) -> Settings:
    home = (home or default_home()).resolve()
    settings = _load_default("settings.toml")
    risk = _load_default("risk_policy.toml")
    fees = _load_default("fees.toml")
    user = home / "config.toml"
    if user.exists():
        settings = _deep_merge(settings, tomllib.loads(user.read_text("utf-8")))
    user_risk = home / "risk_policy.toml"
    if user_risk.exists():
        risk = _deep_merge(risk, tomllib.loads(user_risk.read_text("utf-8")))
    user_fees = home / "fees.toml"
    if user_fees.exists():
        fees = _deep_merge(fees, tomllib.loads(user_fees.read_text("utf-8")))
    if overrides:
        settings = _deep_merge(settings, overrides)
    mode = parse_mode(settings["app"]["mode"])
    return Settings(
        home=home,
        mode=mode,
        raw=settings,
        risk=RiskPolicy.from_dict(risk),
        fees=FeeSchedule.from_dict(fees),
    )
