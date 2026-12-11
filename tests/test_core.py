from decimal import Decimal

import pytest

from psx_agent.core.config import load_settings
from psx_agent.core.lock import AlreadyRunning, ProcessLock
from psx_agent.core.log import redact
from psx_agent.core.modes import LiveTradingDisabled, Mode, parse_mode
from psx_agent.core.money import MoneyError, fmt, mul_rate, pct_of, to_paisa


def test_money_parsing_is_exact():
    assert to_paisa("1,234.56") == 123456
    assert to_paisa(Decimal("0.105")) == 11  # half up
    assert to_paisa(12) == 1200
    assert to_paisa(0.1 + 0.2) == 30  # float only at I/O boundary, repr-based
    with pytest.raises(MoneyError):
        to_paisa("abc")
    with pytest.raises(MoneyError):
        to_paisa(float("nan"))


def test_money_helpers():
    assert fmt(123456) == "PKR 1,234.56"
    assert fmt(-5) == "-PKR 0.05"
    assert pct_of(1_000_000, 50) == 5000  # 0.5% of PKR 10,000 = PKR 50
    assert mul_rate(10000, Decimal("0.0015")) == 15


def test_live_modes_cannot_be_parsed():
    assert parse_mode("paper") is Mode.PAPER
    for m in ("LIVE_APPROVAL", "LIVE_BOUNDED"):
        with pytest.raises(LiveTradingDisabled):
            parse_mode(m)


def test_live_mode_in_config_is_refused(tmp_path):
    (tmp_path / "config.toml").write_text('[app]\nmode = "LIVE_BOUNDED"\n')
    with pytest.raises(LiveTradingDisabled):
        load_settings(tmp_path)


def test_risk_policy_cannot_enable_shorts(tmp_path):
    (tmp_path / "risk_policy.toml").write_text("[rules]\nallow_short = true\n")
    with pytest.raises(ValueError):
        load_settings(tmp_path)


def test_default_settings_are_safe(tmp_path):
    s = load_settings(tmp_path)
    assert s.mode is Mode.PAPER
    assert s.risk.trade_risk_bps == 50 and s.risk.min_cash_reserve_bps == 2000
    assert s.fees.verified is False
    assert s.initial_capital == 1_000_000


def test_process_lock(tmp_path):
    with ProcessLock(tmp_path / "x.lock"):
        with pytest.raises(AlreadyRunning):
            ProcessLock(tmp_path / "x.lock").acquire()
    ProcessLock(tmp_path / "x.lock").acquire().release()


def test_redaction():
    assert "hunter2" not in redact("password=hunter2 token: abc123")
