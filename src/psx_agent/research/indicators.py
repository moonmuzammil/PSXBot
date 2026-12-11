"""Transparent technical indicators (pure functions over pandas Series). Analysis only; never used for money arithmetic."""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    d = close.diff()
    up = d.clip(lower=0)
    dn = -d.clip(upper=0)
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = au / ad.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(ad != 0, 100.0).where(au.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    m = ema(close, fast) - ema(close, slow)
    sig = m.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": m, "signal": sig, "hist": m - sig})


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    pc = close.shift(1)
    return pd.concat([high - low, (high - pc).abs(), (low - pc).abs()], axis=1).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's ATR."""
    return true_range(high, low, close).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def relative_volume(volume: pd.Series, n: int = 20) -> pd.Series:
    """Today's volume over the average of the previous n sessions (excludes today)."""
    return volume / volume.shift(1).rolling(n, min_periods=n).mean()


def prior_high(high: pd.Series, n: int) -> pd.Series:
    """Highest high of the previous n sessions (excludes today) — breakout level."""
    return high.shift(1).rolling(n, min_periods=n).max()


def prior_low(low: pd.Series, n: int) -> pd.Series:
    return low.shift(1).rolling(n, min_periods=n).min()


def swing_lows(low: pd.Series, k: int = 3) -> pd.Series:
    """Local minima confirmed by k bars on each side (only known k bars later)."""
    is_min = low == low.rolling(2 * k + 1, center=True).min()
    return low.where(is_min).shift(k)  # shift so the value appears only when confirmed (no lookahead)


def avg_traded_value(close: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    return (close * volume).rolling(n, min_periods=n).mean()


def compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add the standard feature set to an adjusted OHLCV frame (columns open, high, low, close, volume)."""
    out = df.copy()
    c, h, lo, v = out["close"], out["high"], out["low"], out["volume"]
    out["sma20"], out["sma50"], out["sma100"], out["sma200"] = sma(c, 20), sma(c, 50), sma(c, 100), sma(c, 200)
    out["ema20"] = ema(c, 20)
    out["rsi14"] = rsi(c, 14)
    m = macd(c)
    out["macd"], out["macd_signal"], out["macd_hist"] = m["macd"], m["signal"], m["hist"]
    out["atr14"] = atr(h, lo, c, 14)
    out["atr_pct"] = out["atr14"] / c
    out["rel_vol20"] = relative_volume(v, 20)
    out["high20_prior"], out["low20_prior"] = prior_high(h, 20), prior_low(lo, 20)
    out["high55_prior"] = prior_high(h, 55)
    out["low10_prior"] = prior_low(lo, 10)
    out["last_swing_low"] = swing_lows(lo, 3).ffill()
    out["atv20"] = avg_traded_value(c, v, 20)
    out["range_pos"] = ((c - lo) / (h - lo)).where(h > lo, 0.5)
    out["sma50_slope10"] = out["sma50"] / out["sma50"].shift(10) - 1
    out["sma100_slope20"] = out["sma100"] / out["sma100"].shift(20) - 1
    out["ret20"] = c / c.shift(20) - 1
    out["rsi_max10"] = out["rsi14"].rolling(10, min_periods=1).max()
    return out
