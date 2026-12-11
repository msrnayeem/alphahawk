"""Scheduled dry-run signal scanner (APScheduler).

Every interval this evaluates the built-in strategy and appends the result to the
audit log. It never places orders, so it is safe to run against live data.

    python -m trader.scan --symbol DOGE/USDT --timeframe 1h --interval 300
    python -m trader.scan --cycles 3 --interval 5      # bounded demo
"""

from __future__ import annotations

import argparse
import time
from typing import Sequence

from apscheduler.schedulers.background import BackgroundScheduler

from .audit import AuditLog
from .config import load_config
from .data import MarketData
from .exchange import BinanceFutures
from .strategy import latest


def _equity(exchange: BinanceFutures) -> float:
    balance = exchange.get_balance()
    for key in ("equity_usdt", "total_usdt"):
        value = balance.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return 0.0


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Scheduled dry-run strategy scanner")
    parser.add_argument("--symbol", default="DOGE/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--interval", type=int, default=300)
    parser.add_argument("--cycles", type=int, default=0)
    args = parser.parse_args(argv)

    cfg = load_config()
    audit = AuditLog(cfg.audit_file)
    market = MarketData()
    exchange = BinanceFutures(cfg)

    counter = {"n": 0}

    def job() -> None:
        counter["n"] += 1
        try:
            df = market.fetch_recent(args.symbol, args.timeframe, 200)
            signal = latest(
                df, equity=_equity(exchange), max_notional_usd=cfg.max_position_usd
            )
            audit.write(
                "scan",
                symbol=args.symbol,
                timeframe=args.timeframe,
                side=signal["side"],
                price=signal["price"],
                rsi=signal["rsi"],
                trend=signal["trend"],
                stop=signal["stop"],
                target=signal["target"],
            )
            print(
                f"[scan {counter['n']}] {args.symbol} {args.timeframe} "
                f"{signal['side']} price={signal['price']} rsi={signal['rsi']} "
                f"trend={signal['trend']}"
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[scan {counter['n']}] error: {exc}")

        if args.cycles and counter["n"] >= args.cycles:
            scheduler.shutdown(wait=False)

    scheduler = BackgroundScheduler()
    scheduler.add_job(job, "interval", seconds=args.interval)
    scheduler.start()
    job()  # run immediately once
    try:
        while scheduler.running:
            time.sleep(0.5)
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    main()
