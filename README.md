# Binance AI Trader (USD-M Futures)

An LLM-driven trading assistant for Binance USD-M perpetual futures. You chat with it,
it can read your account and place market orders by calling tools. It ships with hard
risk limits and a kill switch, and it is **safe-by-default** (paper mode).

> **This software can lose real money.** Futures are leveraged and can be liquidated.
> An LLM can and will make wrong decisions. Use at your own risk. Start in paper/testnet.

## Safety model

Every order passes through `trader/risk.py`, which rejects it unless **all** of these hold:

| Limit | Env var | Default |
|---|---|---|
| Symbol allowlist | `SYMBOL_ALLOWLIST` | `BTC/USDT` |
| Max order notional | `MAX_POSITION_USD` | `50` |
| Max leverage | `MAX_LEVERAGE` | `3` |
| Max daily loss (auto-halt) | `MAX_DAILY_LOSS_USD` | `25` |
| Max orders per day | `MAX_ORDERS_PER_DAY` | `20` |
| Kill switch file | `KILL_SWITCH_FILE` | `KILL_SWITCH` |

Closing a position (`close_position`) is always allowed, even if the kill switch is on, so
you are never trapped in a trade.

The container defaults to `TESTNET=true` and `DRY_RUN=true`. Real money requires **three**
explicit changes in `.env`: `TESTNET=false`, `DRY_RUN=false`, and
`CONFIRM_LIVE_TRADING=I_UNDERSTAND_REAL_MONEY`. Without the last one the app refuses to start.

## Docker setup (recommended)

Docker is not installed on this machine yet. Install **Docker Desktop** for Windows first:
<https://www.docker.com/products/docker-desktop/>. Then reboot/relaunch your terminal.

1. Edit `.env`:
   - `LLM_*` is already filled with your Runcomputer key and `deepseek-v4.1-flash-1017`.
   - Leave `BINANCE_API_KEY` / `BINANCE_API_SECRET` empty for paper mode.
   - Keep `TESTNET=true` and `DRY_RUN=true` until you have tested.

2. Build the lightweight image:

   ```powershell
   docker compose build
   ```

3. Run it interactively:

   ```powershell
   docker compose run --rm trader
   ```

4. Or one-shot / autonomous:

   ```powershell
   docker compose run --rm trader --once "what is my balance?"
   docker compose run --rm trader --autoloop --interval 300
   ```

## Web UI

There is a small built-in chat UI (FastAPI + a single HTML page, no build step).

With Docker:

```powershell
docker compose up -d web
# open http://127.0.0.1:8000
```

Or locally:

```powershell
uv run python -m trader --web --port 8000
```

The UI binds to `127.0.0.1` only. It shows a candlestick chart (lightweight-charts) with
EMA 20/50 and BUY markers, a chat box, a live account panel, and the current strategy
signal. `reset chat` clears the LLM's conversation context.

## Strategy, backtesting, scheduling

The bot now trades a **fixed, testable rule** instead of guessing:

- Entry: EMA(20) crosses above EMA(50) and RSI(14) < 70
- Stop: 1.5 x ATR(14) below entry; target: 2R; also exit on EMA cross down
- Size: risk 1% of equity, capped by `MAX_POSITION_USD` and cash

Backtest (fetches history with CCXT, stores candles in DuckDB, writes a QuantStats
HTML report to `reports/backtest.html`):

```powershell
uv run python -m trader.backtest --symbol DOGE/USDT --timeframe 1h --days 90 --init-cash 10
```

Scheduled dry-run scan (APScheduler; evaluates the rule and logs signals, never orders):

```powershell
uv run python -m trader.scan --symbol DOGE/USDT --timeframe 1h --interval 300
```

### Open-source stack

| Repo | Used for | Status |
| --- | --- | --- |
| CCXT | market data + order execution | integrated |
| TA-Lib | EMA / RSI / ATR | integrated |
| DuckDB | candle cache | integrated |
| QuantStats | HTML performance report | integrated |
| lightweight-charts | browser candlestick chart | integrated |
| APScheduler | scheduled signal scans | integrated |
| VectorBT | vectorized backtests | optional; numba conflicts with numpy on Windows, use Linux/Docker |
| Freqtrade | full trading framework | optional; overlaps with this app's execution |
| cryptofeed | real-time trade/order-book streams | not wired yet |
| skfolio | portfolio optimization | not needed for a single pair |

A 90-day DOGE/USDT backtest of the default rules returned roughly **-0.9%** (20 trades,
30% win rate, -7.5% max drawdown). That is the honest baseline: the strategy is not a
money printer, and fees matter. Backtest results are not future returns.

The audit log and kill switch live in the `trader-data` volume:

```powershell
docker compose run --rm trader          # then type: status / exit
docker compose exec trader sh -c "touch /data/KILL_SWITCH"   # if running under `up -d`
```

To stop everything: press `Ctrl+C`, or `docker compose down`.

## Going to TESTNET

1. Create futures testnet keys at <https://testnet.binancefuture.com> (top up with the faucet).
2. Set in `.env`:

   ```dotenv
   TESTNET=true
   DRY_RUN=false
   BINANCE_API_KEY=...
   BINANCE_API_SECRET=...
   ```

3. Rebuild/run. Testnet uses fake money but the real order flow.

## Going LIVE (real money)

Only after paper + testnet behave well:

```dotenv
TESTNET=false
DRY_RUN=false
BINANCE_API_KEY=your_live_key
BINANCE_API_SECRET=your_live_secret
CONFIRM_LIVE_TRADING=I_UNDERSTAND_REAL_MONEY
```

- Create the live key with **Futures trading enabled**, **withdrawals disabled**, and an IP whitelist.
- Binance Futures is unavailable in some countries (e.g. the US). Check your eligibility.
- Start with the smallest `MAX_POSITION_USD` you can.

## Local run without Docker (uv)

```powershell
uv sync
uv run python -m trader                    # interactive
uv run python -m trader --once "status check"
```

## Project layout

```
.env                 your secrets and safety limits (git-ignored)
Dockerfile           python:3.13-slim image
docker-compose.yml   one-command run + persistent data volume
trader/
  config.py          environment/config + live-trading guard
  exchange.py        ccxt Binance USD-M wrapper + paper account
  risk.py            hard limits, daily-loss halt, kill switch
  tools.py           tool schemas + dispatcher (risk-gated)
  agent.py           LLM tool-calling loop
  cli.py             chat REPL / --once / --autoloop / --web
  web.py             FastAPI server for the browser UI
  static/index.html  single-page chat UI
```

## Commands inside the chat

- `status` — balance, positions, risk state
- `reset` — clear the LLM's conversation context
- `exit` — quit

## Disclaimer

Nothing here is financial advice. You are responsible for every order this bot places.
