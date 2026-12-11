"""Market data via CCXT, cached in DuckDB."""

from __future__ import annotations

import time

import ccxt
import duckdb
import pandas as pd


class MarketData:
    """Public USD-M futures candles. Reading needs no API key."""

    def __init__(self, db_path: str = "market.duckdb", spot: bool = False) -> None:
        if spot:
            self.public = ccxt.binance({"enableRateLimit": True})
        else:
            self.public = ccxt.binanceusdm(
                {"enableRateLimit": True, "options": {"defaultType": "future"}}
            )
        self.public.load_markets()
        self.db_path = db_path
        self.spot = spot
        self._con: duckdb.DuckDBPyConnection | None = None

    # --------------------------------------------------------------------- db
    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            self._con = duckdb.connect(self.db_path)
            self._con.execute(
                """
                CREATE TABLE IF NOT EXISTS ohlcv (
                    symbol VARCHAR,
                    timeframe VARCHAR,
                    ts TIMESTAMP,
                    open DOUBLE,
                    high DOUBLE,
                    low DOUBLE,
                    close DOUBLE,
                    volume DOUBLE,
                    PRIMARY KEY (symbol, timeframe, ts)
                )
                """
            )
        return self._con

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    # ----------------------------------------------------------------- symbols
    def resolve(self, symbol: str) -> str:
        raw = symbol.strip().upper()
        if raw in self.public.markets:
            return raw
        by_id = self.public.markets_by_id.get(raw)
        if by_id:
            return by_id[0]["symbol"]
        if "/" in raw:
            base, quote = raw.split("/", 1)
            for candidate in (f"{base}/{quote}:{quote}", f"{base}/{quote}:USDT"):
                if candidate in self.public.markets:
                    return candidate
        raise ValueError(f"Unknown symbol: {symbol!r}")

    # ------------------------------------------------------------------- data
    @staticmethod
    def _to_df(rows: list[list[float]]) -> pd.DataFrame:
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        if not df.empty:
            df["ts"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        return df

    def fetch_recent(
        self, symbol: str, timeframe: str = "1h", limit: int = 300
    ) -> pd.DataFrame:
        resolved = self.resolve(symbol)
        rows = self.public.fetch_ohlcv(resolved, timeframe, limit=int(limit))
        return self._to_df(rows)

    def fetch_history(
        self,
        symbol: str,
        timeframe: str = "1h",
        days: int = 180,
        store: bool = True,
    ) -> pd.DataFrame:
        resolved = self.resolve(symbol)
        since = self.public.milliseconds() - days * 86_400_000
        rows: list[list[float]] = []
        while True:
            batch = self.public.fetch_ohlcv(resolved, timeframe, since=since, limit=1000)
            if not batch:
                break
            rows.extend(batch)
            since = batch[-1][0] + 1
            if len(batch) < 1000:
                break
            time.sleep(self.public.rateLimit / 1000)
        df = self._to_df(rows)
        if store and not df.empty:
            self._store(resolved, timeframe, df)
        return df

    def _store(self, symbol: str, timeframe: str, df: pd.DataFrame) -> None:
        frame = df.copy()
        frame.insert(0, "symbol", symbol)
        frame.insert(1, "timeframe", timeframe)
        self.con.execute(
            "INSERT OR REPLACE INTO ohlcv "
            "SELECT symbol, timeframe, ts, open, high, low, close, volume FROM frame"
        )

    def load_history(
        self, symbol: str, timeframe: str = "1h"
    ) -> pd.DataFrame:
        resolved = self.resolve(symbol)
        df = self.con.execute(
            "SELECT ts, open, high, low, close, volume FROM ohlcv "
            "WHERE symbol = ? AND timeframe = ? ORDER BY ts",
            [resolved, timeframe],
        ).df()
        if not df.empty:
            df["ts"] = pd.to_datetime(df["ts"], utc=True)
        return df
