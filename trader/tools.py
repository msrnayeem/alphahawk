from __future__ import annotations

from typing import Any

from .audit import AuditLog
from .config import Config
from .data import MarketData
from .exchange import BinanceFutures, ExchangeError
from .risk import RiskManager, RiskViolation
from .strategy import latest as strategy_latest


# OpenAI/Anthropic-style function-calling schemas exposed to the model.
TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_account",
            "description": "Get balance/equity, open positions, and current risk status.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_price",
            "description": "Get the latest market price for a futures symbol.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "e.g. BTC/USDT or BTCUSDT"}
                },
                "required": ["symbol"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_order",
            "description": (
                "Place a MARKET order on Binance USD-M futures. "
                "Subject to hard risk limits; oversized orders are rejected."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "side": {"type": "string", "enum": ["buy", "sell"]},
                    "amount": {
                        "type": "number",
                        "description": "Base-asset quantity, e.g. 0.001 for BTC.",
                    },
                    "leverage": {
                        "type": "integer",
                        "description": "Optional leverage to set before ordering.",
                    },
                    "reduce_only": {
                        "type": "boolean",
                        "description": "True to only reduce an existing position.",
                    },
                },
                "required": ["symbol", "side", "amount"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_position",
            "description": "Close the current open position for a symbol with a reduce-only market order.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string"}},
                "required": ["symbol"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_leverage",
            "description": "Set leverage for a symbol, capped by MAX_LEVERAGE.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "leverage": {"type": "integer"},
                },
                "required": ["symbol", "leverage"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_open_orders",
            "description": "Cancel all open orders for a symbol.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string"}},
                "required": ["symbol"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_candles",
            "description": "Get recent OHLCV candles for a futures symbol.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "timeframe": {
                        "type": "string",
                        "description": "ccxt timeframe, e.g. 15m, 1h, 4h. Default 1h.",
                    },
                    "limit": {"type": "integer", "description": "Number of candles (max 500)."},
                },
                "required": ["symbol"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_signal",
            "description": (
                "Evaluate the built-in trend strategy (EMA cross + RSI) and return the "
                "current side, price, stop, target, and risk-sized quantity. Use this "
                "before opening a position."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "timeframe": {"type": "string", "description": "Default 1h."},
                },
                "required": ["symbol"],
                "additionalProperties": False,
            },
        },
    },
]


class ToolDispatcher:
    """Executes model tool calls after risk checks, returning JSON-safe dicts."""

    def __init__(
        self,
        cfg: Config,
        exchange: BinanceFutures,
        risk: RiskManager,
        audit: AuditLog,
        market: MarketData,
    ) -> None:
        self.cfg = cfg
        self.exchange = exchange
        self.risk = risk
        self.audit = audit
        self.market = market

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return handler(**args)
        except (RiskViolation, ExchangeError) as exc:
            self.audit.write("tool_blocked", tool=name, args=args, error=str(exc))
            return {"ok": False, "error": str(exc)}
        except TypeError as exc:
            return {"ok": False, "error": f"Invalid arguments: {exc}"}
        except Exception as exc:  # noqa: BLE001 - surface any exchange failure to the model
            self.audit.write("tool_exception", tool=name, args=args, error=repr(exc))
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------ tools
    def _tool_get_account(self) -> dict[str, Any]:
        return {
            "ok": True,
            "balance": self.exchange.get_balance(),
            "positions": self.exchange.get_positions(),
            "risk": self.risk.status(),
        }

    def _tool_get_price(self, symbol: str) -> dict[str, Any]:
        resolved = self.exchange.resolve_symbol(symbol)
        return {"ok": True, "symbol": resolved, "price": self.exchange.get_price(resolved)}

    def _tool_place_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        leverage: int | None = None,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        resolved = self.exchange.resolve_symbol(symbol)
        price = self.exchange.get_price(resolved)
        amount = float(amount)

        self.risk.check_order(
            resolved,
            side,
            amount,
            price,
            leverage=leverage,
            reduce_only=reduce_only,
        )

        if leverage is not None:
            self.exchange.set_leverage(resolved, int(leverage))
        result = self.exchange.place_order(resolved, side, amount, reduce_only=reduce_only)
        self.risk.record_order()
        self.audit.write(
            "order",
            symbol=resolved,
            side=side,
            amount=amount,
            price=price,
            leverage=leverage,
            reduce_only=reduce_only,
            result=result,
        )
        return {"ok": True, "order": result}

    def _tool_close_position(self, symbol: str) -> dict[str, Any]:
        # Closing reduces risk, so it deliberately bypasses the order caps.
        resolved = self.exchange.resolve_symbol(symbol)
        result = self.exchange.close_position(resolved)
        self.audit.write("close_position", symbol=resolved, result=result)
        return {"ok": True, "result": result}

    def _tool_set_leverage(self, symbol: str, leverage: int) -> dict[str, Any]:
        if int(leverage) > self.cfg.max_leverage:
            raise RiskViolation(
                f"Leverage {int(leverage)}x exceeds MAX_LEVERAGE={self.cfg.max_leverage}x."
            )
        resolved = self.exchange.resolve_symbol(symbol)
        result = self.exchange.set_leverage(resolved, int(leverage))
        self.audit.write("set_leverage", symbol=resolved, leverage=int(leverage))
        return {"ok": True, "result": result}

    def _tool_cancel_open_orders(self, symbol: str) -> dict[str, Any]:
        resolved = self.exchange.resolve_symbol(symbol)
        result = self.exchange.cancel_open_orders(resolved)
        self.audit.write("cancel_open_orders", symbol=resolved, result=result)
        return {"ok": True, "result": result}

    def _equity(self) -> float:
        balance = self.exchange.get_balance()
        for key in ("equity_usdt", "total_usdt"):
            value = balance.get(key)
            if value is not None:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        return 0.0

    def _tool_get_candles(
        self, symbol: str, timeframe: str = "1h", limit: int = 120
    ) -> dict[str, Any]:
        limit = max(10, min(int(limit), 500))
        df = self.market.fetch_recent(symbol, timeframe, limit)
        candles = [
            {
                "ts": row.ts.isoformat(),
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
                "volume": float(row.volume),
            }
            for row in df.itertuples()
        ]
        return {
            "ok": True,
            "symbol": symbol,
            "timeframe": timeframe,
            "candles": candles,
        }

    def _tool_get_signal(self, symbol: str, timeframe: str = "1h") -> dict[str, Any]:
        df = self.market.fetch_recent(symbol, timeframe, 200)
        signal = strategy_latest(
            df, equity=self._equity(), max_notional_usd=self.cfg.max_position_usd
        )
        return {"ok": True, "symbol": symbol, "timeframe": timeframe, "signal": signal}
