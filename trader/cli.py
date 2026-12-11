from __future__ import annotations

import argparse
import sys
import time
from typing import Sequence

# Windows consoles default to cp1252 and crash on characters like "≈".
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

from .agent import TradingAgent, build_system_prompt
from .audit import AuditLog
from .config import Config, assert_safe_to_start, load_config
from .data import MarketData
from .exchange import BinanceFutures, ExchangeError
from .risk import RiskManager
from .tools import ToolDispatcher

console = Console()

AUTOLOOP_PROMPT = (
    "Autonomous review. Check the account, open positions, and price for each allowed "
    "symbol. Decide whether to hold, open, add, reduce, or close. Act only within the "
    "risk limits. Protect capital first. Then report exactly what you did."
)


def build_runtime() -> tuple[
    Config, BinanceFutures, RiskManager, AuditLog, TradingAgent, MarketData
]:
    cfg = load_config()
    assert_safe_to_start(cfg)

    audit = AuditLog(cfg.audit_file)
    try:
        exchange = BinanceFutures(cfg)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"Could not initialise Binance client: {exc}")

    try:
        risk = RiskManager(cfg, exchange, audit)
    except ExchangeError as exc:
        raise SystemExit(f"Bad SYMBOL_ALLOWLIST: {exc}")

    market = MarketData()
    dispatcher = ToolDispatcher(cfg, exchange, risk, audit, market)
    agent = TradingAgent(cfg, dispatcher, build_system_prompt(cfg, risk.status()))
    return cfg, exchange, risk, audit, agent, market


def print_banner(cfg: Config, risk: RiskManager) -> None:
    lines = [
        f"Mode: {cfg.mode_label}",
        f"Testnet: {cfg.testnet}    Dry-run: {cfg.dry_run}",
        f"Allowed symbols: {', '.join(cfg.symbols)}",
        f"Max position: ${cfg.max_position_usd}    Max leverage: {cfg.max_leverage}x",
        f"Max daily loss: ${cfg.max_daily_loss_usd}    Max orders/day: {cfg.max_orders_per_day}",
        f"Audit log: {cfg.audit_file}",
    ]
    if cfg.live_armed:
        title = "[bold red]LIVE TRADING - REAL MONEY[/bold red]"
        style = "red"
    elif cfg.dry_run:
        title = "[bold cyan]PAPER MODE - no real orders[/bold cyan]"
        style = "cyan"
    else:
        title = "[bold yellow]TESTNET[/bold yellow]"
        style = "yellow"
    console.print(Panel("\n".join(lines), title=title, border_style=style))


def print_status(exchange: BinanceFutures, risk: RiskManager) -> None:
    console.print(f"[bold]Balance:[/bold] {exchange.get_balance()}")
    console.print(f"[bold]Positions:[/bold] {exchange.get_positions()}")
    console.print(f"[bold]Risk:[/bold] {risk.status()}")


def repl(exchange: BinanceFutures, risk: RiskManager, agent: TradingAgent) -> None:
    console.print(
        "Chat with the trader. Commands: [bold]status[/bold], [bold]reset[/bold], "
        "[bold]help[/bold], [bold]exit[/bold]."
    )
    while True:
        try:
            text = Prompt.ask("[bold green]you[/bold green]")
        except (EOFError, KeyboardInterrupt):
            console.print("\nbye")
            return

        command = text.strip().lower()
        if command in {"exit", "quit", "q"}:
            console.print("bye")
            return
        if not text.strip():
            continue
        if command in {"reset", "clear"}:
            agent.reset()
            console.print("[dim]Conversation context cleared.[/dim]")
            continue
        if command == "help":
            console.print(
                "Type any instruction (e.g. 'buy 0.001 BTC', 'close my position', "
                "'what is my balance?'). Commands: status, reset, exit."
            )
            continue
        if command == "status":
            try:
                print_status(exchange, risk)
            except Exception as exc:  # noqa: BLE001
                console.print(f"[red]status error:[/red] {exc}")
            continue

        try:
            reply = agent.chat(text)
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]agent error:[/red] {exc}")
            continue
        console.print(Panel(reply, title="agent", border_style="blue"))


def autoloop(
    cfg: Config,
    exchange: BinanceFutures,
    risk: RiskManager,
    agent: TradingAgent,
    interval: int,
    cycles: int = 0,
) -> None:
    console.print(f"[yellow]Autonomous loop every {interval}s. Press Ctrl+C to stop.[/yellow]")
    turn = 0
    while True:
        status = risk.status()
        if status["kill_switch"] or status["halted"]:
            console.print("[red]Kill switch or daily halt active - stopping autoloop.[/red]")
            return
        try:
            reply = agent.chat(AUTOLOOP_PROMPT)
            console.print(Panel(reply, title=f"agent (turn {turn + 1})", border_style="blue"))
        except KeyboardInterrupt:
            console.print("\nstopped")
            return
        except Exception as exc:  # noqa: BLE001
            console.print(f"[red]agent error:[/red] {exc}")

        turn += 1
        if cycles and turn >= cycles:
            console.print("[dim]Reached requested cycles; stopping.[/dim]")
            return
        try:
            time.sleep(interval)
        except KeyboardInterrupt:
            console.print("\nstopped")
            return


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Binance AI futures trader")
    parser.add_argument("--once", metavar="TEXT", help="send one instruction and exit")
    parser.add_argument("--autoloop", action="store_true", help="trade autonomously on a timer")
    parser.add_argument(
        "--interval", type=int, default=300, help="seconds between autoloop turns (default 300)"
    )
    parser.add_argument("--cycles", type=int, default=0, help="stop autoloop after N turns (0 = forever)")
    parser.add_argument("--web", action="store_true", help="start the web chat UI")
    parser.add_argument("--port", type=int, default=8000, help="web UI port (default 8000)")
    args = parser.parse_args(argv)

    if args.web:
        from .web import run

        run(port=args.port)
        return

    cfg, exchange, risk, _audit, agent, _market = build_runtime()
    print_banner(cfg, risk)

    try:
        print_status(exchange, risk)
    except Exception as exc:  # noqa: BLE001
        console.print(f"[yellow]Could not read account yet: {exc}[/yellow]")

    if args.once:
        try:
            reply = agent.chat(args.once)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"agent error: {exc}")
        console.print(Panel(reply, title="agent", border_style="blue"))
        return

    if args.autoloop:
        autoloop(cfg, exchange, risk, agent, args.interval, args.cycles)
        return

    repl(exchange, risk, agent)
