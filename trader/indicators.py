"""Technical indicators, powered by TA-Lib when available."""

from __future__ import annotations

import numpy as np
import pandas as pd

try:  # TA-Lib ships binary wheels on most platforms
    import talib  # type: ignore

    HAS_TALIB = True
except Exception:  # noqa: BLE001
    talib = None
    HAS_TALIB = False


def _arr(series: pd.Series) -> np.ndarray:
    return np.asarray(series, dtype="float64")


def ema(series: pd.Series, period: int) -> pd.Series:
    if HAS_TALIB:
        return pd.Series(talib.EMA(_arr(series), timeperiod=period), index=series.index)
    return series.ewm(span=period, adjust=False).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    if HAS_TALIB:
        return pd.Series(talib.RSI(_arr(series), timeperiod=period), index=series.index)
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    if HAS_TALIB:
        return pd.Series(
            talib.ATR(
                _arr(df["high"]),
                _arr(df["low"]),
                _arr(df["close"]),
                timeperiod=period,
            ),
            index=df.index,
        )
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False).mean()
