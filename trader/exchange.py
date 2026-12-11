from __future__ import annotations

from typing import Any

import ccxt

from .config import Config


class ExchangeError(RuntimeError):
    pass


class PaperAccount:
    """Tiny net-position paper account for DRY_RUN mode."""

    def __init__(self, start_equity: float) -> None:
        self.start = start_equity
        self.realized = 0.0
        # symbol -> {"qty": signed float, "entry": float}
        self.positions: dict[str, dict[str, float]] = {}

    def fill(self, symbol: str, side: str, amount: float, price: float) -> None:
        delta = amount if side == "buy" else -amount
        pos = self.positions.get(symbol)
        if pos is None:
            self.positions[symbol] = {"qty": delta, "entry": price}
            return

        qty = pos["qty"]
        if qty == 0 or (qty > 0) == (delta > 0):
            new_qty = qty + delta
            pos["entry"] = (pos["entry"] * abs(qty) + price * abs(delta)) / abs(new_qty)
            pos["qty"] = new_qty
        else:
            close_amt = min(abs(delta), abs(qty))
            sign = 1.0 if qty > 0 else -1.0
            self.realized += (price - pos["entry"]) * close_amt * sign
            new_qty = qty + delta
            if abs(delta) > abs(qty):
                pos["entry"] = price
            pos["qty"] = new_qty

        if abs(pos["qty"]) < 1e-12:
            self.positions.pop(symbol, None)

    def unrealized(self, prices: dict[str, float]) -> float:
        total = 0.0
        for symbol, pos in self.positions.items():
            mark = prices.get(symbol, pos["entry"])
            total += pos["qty"] * (mark - pos["entry"])
        return total

    def equity(self, prices: dict[str, float]) -> float:
        return self.start + self.realized + self.unrealized(prices)

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {"symbol": symbol, "qty": pos["qty"], "entry": pos["entry"]}
            for symbol, pos in self.positions.items()
        ]


class BinanceFutures:
    """Wrapper around ccxt's binanceusdm for USD-M perpetual futures."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.dry_run = cfg.dry_run
        self.client = ccxt.binanceusdm(
            {
                "apiKey": cfg.binance_api_key or None,
                "secret": cfg.binance_api_secret or None,
                "enableRateLimit": True,
                "options": {"defaultType": "future", "adjustForTimeDifference": True},
            }
        )
        if cfg.testnet:
            self.client.set_sandbox_mode(True)
        self.client.load_markets()
        self.paper = PaperAccount(cfg.paper_start_usdt) if cfg.dry_run else None

    # ------------------------------------------------------------------ symbols
    def resolve_symbol(self, symbol: str) -> str:
        raw = symbol.strip().upper()
        if raw in self.client.markets:
            return raw
        by_id = self.client.markets_by_id.get(raw)
        if by_id:
            return by_id[0]["symbol"]
        if "/" in raw:
            base, quote = raw.split("/", 1)
            for candidate in (f"{base}/{quote}:{quote}", f"{base}/{quote}:USDT"):
                if candidate in self.client.markets:
                    return candidate
        raise ExchangeError(f"Unknown or unsupported futures symbol: {symbol!r}")

    # ------------------------------------------------------------------- market
    def get_price(self, symbol: str) -> float:
        resolved = self.resolve_symbol(symbol)
        ticker = self.client.fetch_ticker(resolved)
        price = ticker.get("last") or ticker.get("close")
        if price is None:
            raise ExchangeError(f"No price available for {resolved}")
        return float(price)

    # ------------------------------------------------------------------ account
    def _mark_prices(self) -> dict[str, float]:
        assert self.paper is not None
        prices: dict[str, float] = {}
        for symbol in list(self.paper.positions):
            try:
                prices[symbol] = self.get_price(symbol)
            except Exception:
                pass
        return prices

    def get_balance(self) -> dict[str, Any]:
        if self.dry_run:
            assert self.paper is not None
            prices = self._mark_prices()
            return {
                "mode": "paper",
                "start_usdt": round(self.paper.start, 4),
                "realized_pnl": round(self.paper.realized, 4),
                "unrealized_pnl": round(self.paper.unrealized(prices), 4),
                "equity_usdt": round(self.paper.equity(prices), 4),
            }

        balance = self.client.fetch_balance()
        usdt = balance.get("USDT", {})
        return {
            "mode": "testnet" if self.cfg.testnet else "live",
            "free_usdt": usdt.get("free"),
            "used_usdt": usdt.get("used"),
            "total_usdt": usdt.get("total"),
        }

    def get_positions(self) -> list[dict[str, Any]]:
        if self.dry_run:
            assert self.paper is not None
            prices = self._mark_prices()
            out: list[dict[str, Any]] = []
            for pos in self.paper.snapshot():
                mark = prices.get(pos["symbol"], pos["entry"])
                out.append(
                    {
                        "symbol": pos["symbol"],
                        "qty": pos["qty"],
                        "side": "long" if pos["qty"] > 0 else "short",
                        "entry_price": pos["entry"],
                        "mark_price": mark,
                        "unrealized_pnl": round(pos["qty"] * (mark - pos["entry"]), 4),
                    }
                )
            return out

        out = []
        for pos in self.client.fetch_positions():
            contracts = float(pos.get("contracts") or 0)
            if not contracts:
                continue
            out.append(
                {
                    "symbol": pos.get("symbol"),
                    "side": pos.get("side"),
                    "contracts": contracts,
                    "entry_price": pos.get("entryPrice"),
                    "mark_price": pos.get("markPrice"),
                    "unrealized_pnl": pos.get("unrealizedPnl"),
                    "leverage": pos.get("leverage"),
                }
            )
        return out

    # ------------------------------------------------------------------- orders
    def get_open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        if self.dry_run:
            return []
        resolved = self.resolve_symbol(symbol) if symbol else None
        orders = self.client.fetch_open_orders(resolved)
        return [
            {
                "id": order.get("id"),
                "symbol": order.get("symbol"),
                "side": order.get("side"),
                "type": order.get("type"),
                "amount": order.get("amount"),
                "price": order.get("price"),
                "status": order.get("status"),
            }
            for order in orders
        ]

    def set_leverage(self, symbol: str, leverage: int) -> dict[str, Any]:
        resolved = self.resolve_symbol(symbol)
        if self.dry_run:
            return {"symbol": resolved, "leverage": leverage, "dry_run": True}
        self.client.set_leverage(leverage, resolved)
        return {"symbol": resolved, "leverage": leverage}

    def place_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        resolved = self.resolve_symbol(symbol)
        side = side.lower()
        if side not in ("buy", "sell"):
            raise ExchangeError("side must be 'buy' or 'sell'")
        if amount <= 0:
            raise ExchangeError("amount must be positive")
        price = self.get_price(resolved)

        if self.dry_run:
            assert self.paper is not None
            self.paper.fill(resolved, side, amount, price)
            return {
                "dry_run": True,
                "symbol": resolved,
                "side": side,
                "amount": amount,
                "avg_price": price,
                "reduce_only": reduce_only,
            }

        params = {"reduceOnly": True} if reduce_only else {}
        order = self.client.create_order(resolved, "market", side, amount, None, params)
        return {
            "id": order.get("id"),
            "symbol": order.get("symbol"),
            "side": order.get("side"),
            "amount": order.get("amount"),
            "status": order.get("status"),
            "average": order.get("average"),
            "reduce_only": reduce_only,
        }

    def close_position(self, symbol: str) -> dict[str, Any]:
        resolved = self.resolve_symbol(symbol)

        if self.dry_run:
            assert self.paper is not None
            pos = self.paper.positions.get(resolved)
            if not pos:
                return {"symbol": resolved, "closed": False, "reason": "no open position"}
            amount = abs(pos["qty"])
            side = "sell" if pos["qty"] > 0 else "buy"
            return self.place_order(resolved, side, amount, reduce_only=True)

        for pos in self.client.fetch_positions([resolved]):
            contracts = float(pos.get("contracts") or 0)
            if contracts:
                side = "sell" if pos.get("side") == "long" else "buy"
                return self.place_order(resolved, side, contracts, reduce_only=True)
        return {"symbol": resolved, "closed": False, "reason": "no open position"}

    def cancel_open_orders(self, symbol: str) -> dict[str, Any]:
        resolved = self.resolve_symbol(symbol)
        if self.dry_run:
            return {"symbol": resolved, "dry_run": True, "cancelled": 0}
        orders = self.client.fetch_open_orders(resolved)
        for order in orders:
            self.client.cancel_order(order["id"], resolved)
        return {"symbol": resolved, "cancelled": len(orders)}
