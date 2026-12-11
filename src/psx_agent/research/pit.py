"""Point-in-time data access: everything is seen as of a session date, never later (spec §8.1, §10)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from ..market.corporate_actions import adjusted_bars
from ..memory.db import Database
from .indicators import compute_features


class PointInTime:
    def __init__(self, db: Database, as_of: date):
        self.db = db
        self.as_of = as_of
        self._cache: dict[str, pd.DataFrame] = {}

    def features(self, symbol: str) -> pd.DataFrame:
        if symbol not in self._cache:
            df = adjusted_bars(self.db, symbol, as_of=self.as_of)
            if not df.empty:
                df = compute_features(df).reset_index(drop=True)
                assert df["session_date"].max() <= self.as_of.isoformat(), "lookahead"
            self._cache[symbol] = df
        return self._cache[symbol]

    def last(self, symbol: str) -> pd.Series | None:
        df = self.features(symbol)
        return None if df.empty else df.iloc[-1]

    def latest_session(self) -> str | None:
        return self.db.scalar(
            "SELECT MAX(b.session_date) FROM market_bars b JOIN instruments i USING(symbol) WHERE i.kind='EQUITY' AND b.session_date <= ?",
            (self.as_of.isoformat(),),
        )


