from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from . import strategy
from .cli import build_runtime
from .data import MarketData
from .yahoo import fetch_candles as fetch_yahoo_candles

STATIC_DIR = Path(__file__).resolve().parent / "static"

_CHART_TTL = 30
_chart_cache: dict[str, tuple[float, dict]] = {}


BINANCE_KEYS = {
    "btcusdt": "BTC",
    "ethusdt": "ETH",
    "etcusdt": "ETC",
    "paxgusdt": "PAXG",
}
YAHOO_KEYS = {"NVDA": "NVDA", "GOLD": "GC=F"}


class MarketStreamer:
    """Streams live Binance klines and polls Yahoo, fanning out to browser clients."""

    def __init__(self) -> None:
        self.clients: set[asyncio.Queue] = set()
        self._tasks: list[asyncio.Task] = []

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self.clients.discard(queue)

    async def _broadcast(self, payload: dict) -> None:
        for queue in list(self.clients):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    async def _binance_loop(self) -> None:
        import websockets

        streams = "/".join(f"{symbol}@kline_1h" for symbol in BINANCE_KEYS)
        url = f"wss://stream.binance.com:9443/stream?streams={streams}"
        while True:
            try:
                async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                    async for raw in ws:
                        data = json.loads(raw)
                        payload = data.get("data") or {}
                        kline = payload.get("k")
                        if not kline:
                            continue
                        key = BINANCE_KEYS.get(str(payload.get("s", "")).lower())
                        if not key:
                            continue
                        await self._broadcast(
                            {
                                "type": "kline",
                                "key": key,
                                "candle": {
                                    "time": int(kline["t"] // 1000),
                                    "open": float(kline["o"]),
                                    "high": float(kline["h"]),
                                    "low": float(kline["l"]),
                                    "close": float(kline["c"]),
                                },
                            }
                        )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                await asyncio.sleep(3)

    async def _yahoo_loop(self) -> None:
        while True:
            for key, ticker in YAHOO_KEYS.items():
                try:
                    candles, _meta = await asyncio.to_thread(
                        fetch_yahoo_candles, ticker, "1h", "1mo"
                    )
                    if candles:
                        await self._broadcast(
                            {"type": "kline", "key": key, "candle": candles[-1]}
                        )
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(10)

    def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._binance_loop()),
            asyncio.create_task(self._yahoo_loop()),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []


def _ema(values: list[float], period: int) -> list[float]:
    multiplier = 2 / (period + 1)
    output: list[float] = []
    previous: float | None = None
    for value in values:
        previous = value if previous is None else value * multiplier + previous * (1 - multiplier)
        output.append(previous)
    return output


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio

    cfg, exchange, risk, audit, agent, market = build_runtime()
    app.state.cfg = cfg
    app.state.exchange = exchange
    app.state.risk = risk
    app.state.audit = audit
    app.state.agent = agent
    app.state.market = market
    app.state.spot_market = MarketData(spot=True)
    app.state.lock = asyncio.Lock()
    streamer = MarketStreamer()
    app.state.streamer = streamer
    streamer.start()
    audit.write("web_start", mode=cfg.mode_label)
    try:
        yield
    finally:
        await streamer.stop()


app = FastAPI(title="Binance AI Trader", lifespan=lifespan)


class ChatIn(BaseModel):
    message: str


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def status() -> dict:
    cfg = app.state.cfg
    return {
        "live": cfg.live_armed,
        "dry_run": cfg.dry_run,
        "testnet": cfg.testnet,
        "mode": cfg.mode_label,
        "risk": app.state.risk.status(),
        "balance": app.state.exchange.get_balance(),
        "positions": app.state.exchange.get_positions(),
    }


def _equity() -> float:
    balance = app.state.exchange.get_balance()
    for key in ("equity_usdt", "total_usdt"):
        value = balance.get(key)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return 0.0


@app.get("/api/candles")
def candles(symbol: str = "DOGE/USDT", timeframe: str = "1h", limit: int = 300) -> dict:
    cfg = app.state.cfg
    df = app.state.market.fetch_recent(symbol, timeframe, max(50, min(int(limit), 500)))
    computed = strategy.compute(df)

    out_candles = []
    ema_fast = []
    ema_slow = []
    markers = []
    for row in computed.itertuples():
        stamp = int(row.ts.timestamp())
        out_candles.append(
            {
                "time": stamp,
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
            }
        )
        if row.ema_fast == row.ema_fast:  # not NaN
            ema_fast.append({"time": stamp, "value": round(float(row.ema_fast), 8)})
        if row.ema_slow == row.ema_slow:
            ema_slow.append({"time": stamp, "value": round(float(row.ema_slow), 8)})
        if bool(row.entry):
            markers.append(
                {
                    "time": stamp,
                    "position": "belowBar",
                    "color": "#2ecc71",
                    "shape": "arrowUp",
                    "text": "BUY",
                }
            )

    signal = strategy.latest(
        df, equity=_equity(), max_notional_usd=cfg.max_position_usd
    )
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": out_candles,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
        "markers": markers[-25:],
        "signal": signal,
    }


@app.get("/api/chart")
def chart(
    symbol: str = "BTC/USDT",
    source: str = "binance",
    timeframe: str = "1h",
    limit: int = 300,
    range: str = "1mo",
) -> dict:
    key = f"{source}|{symbol}|{timeframe}|{range}|{limit}"
    cached = _chart_cache.get(key)
    if cached and time.time() - cached[0] < _CHART_TTL:
        return cached[1]

    if source == "yahoo":
        candles, meta = fetch_yahoo_candles(symbol, interval=timeframe, range_=range)
        currency = meta.get("currency", "")
        label = f"{symbol} ({currency})" if currency else symbol
    else:
        market = app.state.spot_market if source == "spot" else app.state.market
        df = market.fetch_recent(
            symbol, timeframe, max(50, min(int(limit), 500))
        )
        candles = [
            {
                "time": int(row.ts.timestamp()),
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
            }
            for row in df.itertuples()
        ]
        label = symbol

    if candles:
        closes = [c["close"] for c in candles]
        fast = _ema(closes, 20)
        slow = _ema(closes, 50)
        ema_fast = [{"time": c["time"], "value": round(v, 8)} for c, v in zip(candles, fast)]
        ema_slow = [{"time": c["time"], "value": round(v, 8)} for c, v in zip(candles, slow)]
    else:
        ema_fast, ema_slow = [], []

    payload = {
        "symbol": symbol,
        "source": source,
        "label": label,
        "candles": candles,
        "ema_fast": ema_fast,
        "ema_slow": ema_slow,
    }
    _chart_cache[key] = (time.time(), payload)
    return payload


@app.get("/api/signal")
def signal(symbol: str = "DOGE/USDT", timeframe: str = "1h") -> dict:
    cfg = app.state.cfg
    df = app.state.market.fetch_recent(symbol, timeframe, 200)
    return {
        "ok": True,
        "symbol": symbol,
        "timeframe": timeframe,
        "signal": strategy.latest(
            df, equity=_equity(), max_notional_usd=cfg.max_position_usd
        ),
    }


@app.post("/api/chat")
async def chat(body: ChatIn):
    text = body.message.strip()
    if not text:
        return JSONResponse({"ok": False, "error": "empty message"}, status_code=400)
    async with app.state.lock:
        try:
            reply = await run_in_threadpool(app.state.agent.chat, text)
        except Exception as exc:  # noqa: BLE001
            app.state.audit.write("web_chat_error", error=repr(exc))
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
    return {"ok": True, "reply": reply}


@app.post("/api/reset")
async def reset() -> dict:
    async with app.state.lock:
        app.state.agent.reset()
    return {"ok": True}


@app.websocket("/ws/market")
async def market_socket(websocket: WebSocket) -> None:
    await websocket.accept()
    queue = app.state.streamer.subscribe()
    try:
        while True:
            payload = await queue.get()
            await websocket.send_json(payload)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        app.state.streamer.unsubscribe(queue)


def run(host: str | None = None, port: int | None = None) -> None:
    import uvicorn

    uvicorn.run(
        app,
        host=host or os.getenv("WEB_HOST", "127.0.0.1"),
        port=int(port or os.getenv("WEB_PORT", "8000")),
        log_level="info",
    )


if __name__ == "__main__":
    run()
