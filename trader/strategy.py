"""A simple, fully-specified long-only trend strategy.

Rules
-----
Entry : EMA(fast) crosses above EMA(slow) AND RSI < rsi_max
Stop  : entry - sl_atr * ATR
Target: entry + tp_r * (entry - stop)   (i.e. 2R by default)
Exit  : stop, target, or EMA cross back down
Size  : risk `risk_pct` of equity per trade, capped by max notional and cash
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from . import indicators


@dataclass(frozen=True)
class StrategyParams:
    ema_fast: int = 20
    ema_slow: int = 50
    rsi_period: int = 14
    atr_period: int = 14
    rsi_max: float = 70.0
    sl_atr: float = 1.5
    tp_r: float = 2.0
    risk_pct: float = 0.01
    fee: float = 0.0005  # taker fee per side


DEFAULTS = StrategyParams()


def compute(df: pd.DataFrame, params: StrategyParams = DEFAULTS) -> pd.DataFrame:
    out = df.copy()
    out["ema_fast"] = indicators.ema(out["close"], params.ema_fast)
    out["ema_slow"] = indicators.ema(out["close"], params.ema_slow)
    out["rsi"] = indicators.rsi(out["close"], params.rsi_period)
    out["atr"] = indicators.atr(out, params.atr_period)

    prev_fast = out["ema_fast"].shift(1)
    prev_slow = out["ema_slow"].shift(1)
    out["cross_up"] = (out["ema_fast"] > out["ema_slow"]) & (prev_fast <= prev_slow)
    out["cross_dn"] = (out["ema_fast"] < out["ema_slow"]) & (prev_fast >= prev_slow)
    out["entry"] = out["cross_up"] & (out["rsi"] < params.rsi_max)
    out["exit"] = out["cross_dn"]
    return out


def latest(
    df: pd.DataFrame,
    params: StrategyParams = DEFAULTS,
    equity: float = 10.0,
    max_notional_usd: float = 6.0,
) -> dict:
    """Return the current rule state and a risk-sized order suggestion."""
    computed = compute(df, params)
    row = computed.iloc[-1]
    price = float(row["close"])
    atr_value = float(row["atr"]) if pd.notna(row["atr"]) else price * 0.02

    stop = price - params.sl_atr * atr_value
    risk_per_unit = price - stop
    target = price + params.tp_r * risk_per_unit

    side = "long" if bool(row["entry"]) else "flat"
    trend = "up" if row["ema_fast"] > row["ema_slow"] else "down"

    risk_usd = max(equity, 0.0) * params.risk_pct
    qty = risk_usd / risk_per_unit if risk_per_unit > 0 else 0.0
    qty = min(qty, max_notional_usd / price if price else 0.0, equity / price if price else 0.0)
    notional = qty * price

    if side == "long" and notional < 5.0:
        reason = "signal present, but $5 venue minimum notional is not reachable"
    elif side == "long":
        reason = "EMA fast crossed above slow with RSI below the cap"
    else:
        reason = "no fresh entry signal; wait for an EMA cross"

    return {
        "side": side,
        "reason": reason,
        "price": round(price, 8),
        "trend": trend,
        "ema_fast": round(float(row["ema_fast"]), 8),
        "ema_slow": round(float(row["ema_slow"]), 8),
        "rsi": round(float(row["rsi"]), 2) if pd.notna(row["rsi"]) else None,
        "atr": round(atr_value, 8),
        "stop": round(stop, 8),
        "target": round(target, 8),
        "qty": round(qty, 8),
        "notional_usd": round(notional, 4),
        "risk_usd": round(risk_usd, 4),
        "params": asdict(params),
    }
