# AlphaHawk

**AI-assisted trading dashboard for Binance USD-M perpetual futures.** Live multi-market
charts, an LLM chat operator, a rule-based strategy, and hard-coded risk limits. It ships
in **paper mode** by default.

![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![Mode](https://img.shields.io/badge/default-paper%20%2F%20testnet-yellow)
![Status](https://img.shields.io/badge/status-experimental-orange)

> **Not financial advice. No profit is guaranteed.** Futures are leveraged and can be
> liquidated. An LLM can and will make wrong decisions. Most short-term strategies lose
> money after fees. Use at your own risk, start in paper/testnet, and never risk money you
> cannot afford to lose.

---

## Features

- **Live market dashboard** — six candlestick panels with EMA(20)/EMA(50) overlays.
  BTC/ETH/ETC/PAXG stream from Binance Spot over a WebSocket; NVDA and GOLD come from
  Yahoo Finance (delayed, display-only).
- **LLM operator** — chat with an OpenAI-compatible model that can read the account,
  inspect candles, evaluate the strategy, and place orders through tools.
- **Rule-based strategy** — EMA cross + RSI filter, ATR stop, 2R target, risk-sized
  entries. The model does not free-hand trades when the signal is flat.
- **Hard risk engine** — every order is vetted for symbol allowlist, max notional, max
  leverage, daily loss, daily order count, and a kill switch.
- **Backtesting** — pandas event-driven backtester + QuantStats HTML report, with candles
  cached in DuckDB.
- **Scheduled scans** — APScheduler evaluates the rule on an interval and logs signals.
- **Paper account** — simulated fills, PnL, and equity; no exchange keys required.
- **Audit log** — every decision and order is appended to JSONL.
- **Safe by default** — refuses to trade real money unless explicitly armed.

## Architecture

```mermaid
flowchart LR
    UI[Web UI<br/>lightweight-charts] -->|chat / REST| API[FastAPI]
    API -->|WebSocket| WS[Binance Spot streams]
    API -->|candles| DATA[CCXT + Yahoo]
    DATA --> DB[(DuckDB)]
    API --> LLM[OpenAI-compatible LLM]
    LLM -->|tool calls| TOOLS[Risk-gated tools]
    TOOLS --> RISK[Risk manager]
    RISK --> EX[ccxt<br/>Binance USD-M futures]
    RISK --> PAPER[Paper account]
```

## Quick start

### Docker (recommended)

```bash
cp .env.example .env        # then fill in your values
docker compose build
docker compose run --rm trader          # interactive chat
docker compose up -d web                # dashboard at http://127.0.0.1:8000
```

One-shot and autonomous:

```bash
docker compose run --rm trader --once "what is my balance?"
docker compose run --rm trader --autoloop --interval 300
```

Images are based on `python:3.13-slim`, run as a non-root user, and keep the audit log and
kill switch in the `trader-data` volume.

### Local (uv)

```bash
uv sync
uv run python -m trader                     # interactive REPL
uv run python -m trader --web --port 8000   # web dashboard
uv run python -m trader --once "status"
```

## Configuration

Copy `.env.example` to `.env`. Key settings:

| Variable | Meaning | Default |
| --- | --- | --- |
| `LLM_BASE_URL` | OpenAI-compatible endpoint | `https://api.runcomputer.id/v1` |
| `LLM_API_KEY` | LLM provider key | — |
| `LLM_MODEL` | Model name | `deepseek-v4.1-flash-1017` |
| `BINANCE_API_KEY` / `BINANCE_API_SECRET` | Exchange credentials (not needed in paper mode) | — |
| `TESTNET` | Use Binance futures testnet | `true` |
| `DRY_RUN` | Simulate fills locally (no exchange calls) | `true` |
| `CONFIRM_LIVE_TRADING` | Must equal `I_UNDERSTAND_REAL_MONEY` for live | — |
| `SYMBOL_ALLOWLIST` | Comma-separated tradable symbols | `DOGE/USDT` |
| `MAX_POSITION_USD` | Max notional per order | `6` |
| `MAX_LEVERAGE` | Max leverage | `1` |
| `MAX_DAILY_LOSS_USD` | Auto-halt threshold | `3` |
| `MAX_ORDERS_PER_DAY` | Order cap | `6` |
| `PAPER_START_USDT` | Paper starting balance | `10` |
| `KILL_SWITCH_FILE` | File whose presence blocks new orders | `KILL_SWITCH` |
| `AUDIT_FILE` | JSONL audit log path | `audit.log` |

## Web dashboard

The UI binds to `127.0.0.1` only and has no authentication — do not expose it publicly.

- Candlestick charts with EMA 20/50 and BUY markers
- Live price and candle updates over `/ws/market`
- Chat box wired to the LLM operator
- Account panel (equity, positions, orders used, halt state, kill switch)
- Current strategy signal (side, RSI, stop, target, size)

## Strategy

The default rule is deliberately small and fully specified:

- **Entry:** EMA(20) crosses above EMA(50) and RSI(14) < 70
- **Stop:** 1.5 × ATR(14) below entry
- **Target:** 2R (twice the stop distance)
- **Exit:** stop, target, or EMA cross back down
- **Size:** risk 1% of equity per trade, capped by `MAX_POSITION_USD` and cash

### Backtest

```bash
uv run python -m trader.backtest --symbol DOGE/USDT --timeframe 1h --days 90 --init-cash 10
```

A 90-day DOGE/USDT run of the default rules returned roughly **−0.9%** (20 trades, 30% win
rate, −7.5% max drawdown, ~$0.12 fees). Reports are written to `reports/backtest.html`.
That is the honest baseline, not a promise: backtests are not future returns.

### Scheduled scans

```bash
uv run python -m trader.scan --symbol DOGE/USDT --timeframe 1h --interval 300
```

## Safety model

`trader/risk.py` is the single gatekeeper. An order is rejected unless **all** limits pass:

| Check | Enforced |
| --- | --- |
| Symbol allowlist | yes |
| Max order notional | yes |
| Max leverage | yes |
| Daily loss auto-halt | yes |
| Daily order cap | yes |
| Kill switch file | yes |

Closing a position is always allowed, even with the kill switch on, so you are never trapped
in a trade.

Live trading requires **three** explicit changes: `TESTNET=false`, `DRY_RUN=false`, and
`CONFIRM_LIVE_TRADING=I_UNDERSTAND_REAL_MONEY`. Without the last one the app refuses to
start.

### Testnet

1. Create futures keys at <https://testnet.binancefuture.com>.
2. Set `TESTNET=true`, `DRY_RUN=false`, and add `BINANCE_API_KEY` / `BINANCE_API_SECRET`.

### Live (real money)

Only after paper and testnet behave well:

```dotenv
TESTNET=false
DRY_RUN=false
BINANCE_API_KEY=your_live_key
BINANCE_API_SECRET=your_live_secret
CONFIRM_LIVE_TRADING=I_UNDERSTAND_REAL_MONEY
```

Use a key with **futures trading enabled**, **withdrawals disabled**, and an IP whitelist.
Binance Futures is unavailable in some regions. Start with the smallest limits you can.

## Project layout

```
trader/
  config.py       environment config + live-trading guard
  exchange.py     ccxt Binance USD-M wrapper + paper account
  risk.py         hard limits, daily-loss halt, kill switch
  strategy.py     EMA/RSI/ATR rule + position sizing
  indicators.py   TA-Lib indicators (pure-pandas fallback)
  data.py         CCXT candles + DuckDB cache
  yahoo.py        Yahoo Finance candles for stocks/commodities
  tools.py        tool schemas + risk-gated dispatcher
  agent.py        LLM tool-calling loop
  backtest.py     pandas backtester + QuantStats report
  scan.py         APScheduler signal scanner
  cli.py          REPL / --once / --autoloop / --web
  web.py          FastAPI app + market streamer
  static/index.html
Dockerfile
docker-compose.yml
```

## Built with

[CCXT](https://github.com/ccxt/ccxt) · [TA-Lib](https://github.com/TA-Lib/ta-lib-python) ·
[DuckDB](https://github.com/duckdb/duckdb) ·
[QuantStats](https://github.com/ranaroussi/quantstats) ·
[APScheduler](https://github.com/agronholm/apscheduler) ·
[Lightweight Charts](https://github.com/tradingview/lightweight-charts) ·
[FastAPI](https://fastapi.tiangolo.com)

VectorBT and Freqtrade are optional research tools that overlap with this project's
backtester and execution layer.

## Disclaimer

Nothing in this repository is financial advice. You are responsible for every order this
software places. The authors accept no liability for losses. If you do not understand
futures, leverage, funding, and liquidation, do not use this with real money.
