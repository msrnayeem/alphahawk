from __future__ import annotations

import datetime as dt
from typing import Any

from .audit import AuditLog
from .config import Config
from .exchange import BinanceFutures


class RiskViolation(RuntimeError):
    """Raised when an order would break one of the hard safety limits."""


class RiskManager:
    """Central gatekeeper. Every order must pass through here."""

    def __init__(self, cfg: Config, exchange: BinanceFutures, audit: AuditLog) -> None:
        self.cfg = cfg
        self.exchange = exchange
        self.audit = audit
        self._day = dt.date.today()
        self._orders_today = 0
        self._day_start_equity: float | None = None
        self._halted = False
        self._allowed = {exchange.resolve_symbol(sym) for sym in cfg.symbols}

    # ---------------------------------------------------------------- internals
    def _equity(self) -> float | None:
        balance = self.exchange.get_balance()
        for key in ("equity_usdt", "total_usdt"):
            value = balance.get(key)
            if value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        return None

    def _roll_day(self) -> None:
        today = dt.date.today()
        if today != self._day:
            self._day = today
            self._orders_today = 0
            self._day_start_equity = None
            self._halted = False
            self.audit.write("day_rollover", day=str(today))

    def _kill_switch_active(self) -> bool:
        return self.cfg.kill_switch_file.exists()

    def _check_daily_loss(self) -> None:
        equity = self._equity()
        if self._day_start_equity is None:
            if equity is not None:
                self._day_start_equity = equity
            return
        if equity is None:
            return
        loss = self._day_start_equity - equity
        if loss >= self.cfg.max_daily_loss_usd:
            self._halted = True
            self.audit.write(
                "daily_loss_halt",
                day_start=self._day_start_equity,
                equity=equity,
                loss=round(loss, 4),
            )
            raise RiskViolation(
                f"Daily loss limit hit (-${loss:.2f} >= ${self.cfg.max_daily_loss_usd:.2f}). "
                "Trading is halted for today."
            )

    # ---------------------------------------------------------------------- api
    def check_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        leverage: int | None = None,
        reduce_only: bool = False,
    ) -> None:
        self._roll_day()

        if self._kill_switch_active():
            raise RiskViolation(
                f"Kill switch file exists ({self.cfg.kill_switch_file}). Remove it to resume."
            )
        if self._halted:
            raise RiskViolation("Trading halted for the day after hitting the daily loss limit.")

        resolved = self.exchange.resolve_symbol(symbol)
        if resolved not in self._allowed:
            allowed = ", ".join(sorted(self._allowed))
            raise RiskViolation(f"{resolved} is not allowed. SYMBOL_ALLOWLIST = [{allowed}].")

        if amount is None or amount <= 0:
            raise RiskViolation("Order amount must be positive.")

        if leverage is not None and int(leverage) > self.cfg.max_leverage:
            raise RiskViolation(
                f"Leverage {int(leverage)}x exceeds MAX_LEVERAGE={self.cfg.max_leverage}x."
            )

        notional = amount * price
        if not reduce_only and notional > self.cfg.max_position_usd:
            raise RiskViolation(
                f"Order notional ${notional:.2f} exceeds MAX_POSITION_USD="
                f"${self.cfg.max_position_usd:.2f}."
            )

        if self._orders_today >= self.cfg.max_orders_per_day:
            raise RiskViolation(
                f"Daily order cap reached ({self.cfg.max_orders_per_day} orders)."
            )

        self._check_daily_loss()

    def record_order(self) -> None:
        self._orders_today += 1
        self.audit.write("order_count", orders_today=self._orders_today)

    def status(self) -> dict[str, Any]:
        equity = self._equity()
        return {
            "mode": self.cfg.mode_label,
            "halted": self._halted,
            "kill_switch": self._kill_switch_active(),
            "orders_today": self._orders_today,
            "max_orders_per_day": self.cfg.max_orders_per_day,
            "day_start_equity": self._day_start_equity,
            "equity": equity,
            "max_position_usd": self.cfg.max_position_usd,
            "max_leverage": self.cfg.max_leverage,
            "max_daily_loss_usd": self.cfg.max_daily_loss_usd,
            "symbols": sorted(self._allowed),
        }
