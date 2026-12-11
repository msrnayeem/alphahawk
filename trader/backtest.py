"""Pandas event-driven backtester for the trend strategy."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import pandas as pd

from .data import MarketData
from .strategy import DEFAULTS, StrategyParams, compute


@dataclass
class Trade:
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry: float
    exit: float
    qty: float
    pnl: float
    fees: float
    reason: str


@dataclass
class BacktestResult:
    equity: pd.Series
    trades: list[Trade]
    fees_total: float
    params: StrategyParams
    init_cash: float

    @property
    def returns(self) -> pd.Series:
        return self.equity.pct_change().dropna()

    def stats(self) -> dict:
        eq = self.equity
        if eq.empty:
            return {}
        total_return = eq.iloc[-1] / eq.iloc[0] - 1
        drawdown = (eq / eq.cummax() - 1).min()
        wins = [t for t in self.trades if t.pnl > 0]
        losses = [t for t in self.trades if t.pnl <= 0]
        gross_win = sum(t.pnl for t in wins)
        gross_loss = -sum(t.pnl for t in losses)
        return {
            "start_equity": round(float(eq.iloc[0]), 4),
            "end_equity": round(float(eq.iloc[-1]), 4),
            "total_return_pct": round(float(total_return) * 100, 2),
            "max_drawdown_pct": round(float(drawdown) * 100, 2),
            "trades": len(self.trades),
            "win_rate_pct": round(100 * len(wins) / len(self.trades), 1) if self.trades else 0.0,
            "avg_trade_usd": round(sum(t.pnl for t in self.trades) / len(self.trades), 4)
            if self.trades
            else 0.0,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            "fees_usd": round(self.fees_total, 4),
        }


def run(
    df: pd.DataFrame,
    params: StrategyParams = DEFAULTS,
    init_cash: float = 10.0,
    max_notional_usd: float = 6.0,
    min_notional: float = 5.0,
) -> BacktestResult:
    data = compute(df, params)
    cash = init_cash
    qty = 0.0
    entry_price = 0.0
    entry_time: pd.Timestamp | None = None
    entry_fee = 0.0
    stop = 0.0
    target = 0.0
    trades: list[Trade] = []
    equity_values: list[float] = []
    fees_total = 0.0

    for i in range(len(data)):
        row = data.iloc[i]
        ts = row["ts"]
        price = float(row["close"])

        if qty > 0:
            low, high = float(row["low"]), float(row["high"])
            exit_price = None
            reason = ""
            if low <= stop:
                exit_price, reason = stop, "stop"
            elif high >= target:
                exit_price, reason = target, "target"
            elif bool(row["exit"]):
                exit_price, reason = price, "cross"
            if exit_price is not None:
                proceeds = exit_price * qty
                fee = proceeds * params.fee
                cash += proceeds - fee
                fees_total += fee
                pnl = (exit_price - entry_price) * qty - entry_fee - fee
                trades.append(
                    Trade(
                        entry_time=entry_time,  # type: ignore[arg-type]
                        exit_time=ts,
                        entry=entry_price,
                        exit=exit_price,
                        qty=qty,
                        pnl=pnl,
                        fees=entry_fee + fee,
                        reason=reason,
                    )
                )
                qty = 0.0
                entry_price = 0.0

        if qty == 0 and bool(row["entry"]):
            atr_value = float(row["atr"]) if pd.notna(row["atr"]) else price * 0.02
            stop = price - params.sl_atr * atr_value
            target = price + params.tp_r * (price - stop)
            risk_usd = cash * params.risk_pct
            distance = price - stop
            size = risk_usd / distance if distance > 0 else 0.0
            size = min(size, max_notional_usd / price, cash / price)
            if size * price >= min_notional:
                cost = price * size
                fee = cost * params.fee
                cash -= cost + fee
                fees_total += fee
                qty = size
                entry_price = price
                entry_time = ts
                entry_fee = fee

        equity_values.append(cash + qty * price)

    equity = pd.Series(
        equity_values, index=pd.DatetimeIndex(data["ts"]), name="equity"
    )
    return BacktestResult(equity, trades, fees_total, params, init_cash)


def write_report(result: BacktestResult, symbol: str, out_dir: str = "reports") -> Path | None:
    try:
        import quantstats as qs

        out = Path(out_dir)
        out.mkdir(exist_ok=True)
        returns = result.returns.copy()
        returns.index = pd.to_datetime(returns.index, utc=True)
        target = out / "backtest.html"
        qs.reports.html(returns, output=str(target), title=f"{symbol} backtest")
        return target
    except Exception as exc:  # noqa: BLE001
        print(f"(QuantStats report skipped: {exc})")
        return None


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Backtest the trend strategy")
    parser.add_argument("--symbol", default="DOGE/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--init-cash", type=float, default=10.0)
    parser.add_argument("--max-notional", type=float, default=6.0)
    parser.add_argument("--fast", type=int, default=20)
    parser.add_argument("--slow", type=int, default=50)
    parser.add_argument("--rsi-max", type=float, default=70.0)
    parser.add_argument("--sl-atr", type=float, default=1.5)
    parser.add_argument("--tp-r", type=float, default=2.0)
    args = parser.parse_args(argv)

    params = StrategyParams(
        ema_fast=args.fast,
        ema_slow=args.slow,
        rsi_max=args.rsi_max,
        sl_atr=args.sl_atr,
        tp_r=args.tp_r,
    )

    market = MarketData()
    print(f"Fetching {args.days}d of {args.timeframe} candles for {args.symbol} ...")
    df = market.fetch_history(args.symbol, args.timeframe, days=args.days)
    if df.empty:
        raise SystemExit("No candles returned.")
    print(f"{len(df)} candles loaded.\n")

    result = run(df, params, init_cash=args.init_cash, max_notional_usd=args.max_notional)
    stats = result.stats()
    width = max(len(k) for k in stats)
    for key, value in stats.items():
        print(f"{key:>{width}} : {value}")

    if result.trades:
        print("\nClosed trades:")
        for trade in result.trades:
            print(
                f"  {trade.entry_time:%Y-%m-%d %H:%M} -> {trade.exit_time:%Y-%m-%d %H:%M} "
                f"| {trade.reason:<6} | qty {trade.qty:.4f} | pnl ${trade.pnl:+.4f} "
                f"| fees ${trade.fees:.4f}"
            )
    else:
        print("\nNo trades were taken in this window.")

    report = write_report(result, args.symbol)
    if report:
        print(f"\nHTML report: {report}")

    cutoff = df["ts"].iloc[-1]
    print(f"\nAs of {cutoff:%Y-%m-%d %H:%M UTC}")


if __name__ == "__main__":
    main()
