from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

CONFIRM_PHRASE = "I_UNDERSTAND_REAL_MONEY"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, str(default))))
    except ValueError:
        return default


def _split(raw: str, default: list[str]) -> tuple[str, ...]:
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return tuple(items or default)


@dataclass(frozen=True)
class Config:
    binance_api_key: str
    binance_api_secret: str
    testnet: bool
    dry_run: bool
    confirm_live: str
    symbols: tuple[str, ...]
    max_position_usd: float
    max_leverage: int
    max_daily_loss_usd: float
    max_orders_per_day: int
    paper_start_usdt: float
    kill_switch_file: Path
    audit_file: Path
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float

    @property
    def live_armed(self) -> bool:
        """True only when orders will hit the real exchange with real money."""
        return (not self.testnet) and (not self.dry_run)

    @property
    def mode_label(self) -> str:
        if self.live_armed:
            return "LIVE — REAL MONEY"
        if self.dry_run:
            return "PAPER / DRY-RUN"
        return "TESTNET"

    @property
    def has_binance_keys(self) -> bool:
        return bool(self.binance_api_key and self.binance_api_secret)


def load_config() -> Config:
    return Config(
        binance_api_key=_env("BINANCE_API_KEY"),
        binance_api_secret=_env("BINANCE_API_SECRET"),
        testnet=_bool("TESTNET", True),
        dry_run=_bool("DRY_RUN", True),
        confirm_live=_env("CONFIRM_LIVE_TRADING"),
        symbols=_split(_env("SYMBOL_ALLOWLIST", "BTC/USDT"), ["BTC/USDT"]),
        max_position_usd=_float("MAX_POSITION_USD", 50.0),
        max_leverage=_int("MAX_LEVERAGE", 3),
        max_daily_loss_usd=_float("MAX_DAILY_LOSS_USD", 25.0),
        max_orders_per_day=_int("MAX_ORDERS_PER_DAY", 20),
        paper_start_usdt=_float("PAPER_START_USDT", 1000.0),
        kill_switch_file=Path(_env("KILL_SWITCH_FILE", str(PROJECT_ROOT / "KILL_SWITCH"))),
        audit_file=Path(_env("AUDIT_FILE", str(PROJECT_ROOT / "audit.log"))),
        llm_base_url=_env("LLM_BASE_URL", "https://api.runcomputer.id/v1"),
        llm_api_key=_env("LLM_API_KEY"),
        llm_model=_env("LLM_MODEL", "deepseek-v4.1-flash-1017"),
        llm_temperature=_float("LLM_TEMPERATURE", 0.2),
    )


def assert_safe_to_start(cfg: Config) -> None:
    """Refuse to trade real money unless the operator explicitly armed it."""
    if cfg.live_armed and cfg.confirm_live != CONFIRM_PHRASE:
        raise SystemExit(
            "\nREFUSING TO START LIVE TRADING.\n"
            "TESTNET=false and DRY_RUN=false means REAL MONEY on Binance Futures.\n"
            "This is irreversible once an order fills.\n\n"
            "If you truly want this, set in .env:\n"
            f"    CONFIRM_LIVE_TRADING={CONFIRM_PHRASE}\n\n"
            "Please start with TESTNET=true or DRY_RUN=true first.\n"
        )
    if not cfg.dry_run and not cfg.has_binance_keys:
        raise SystemExit(
            "\nNo Binance API keys found.\n"
            "Set BINANCE_API_KEY and BINANCE_API_SECRET in .env, "
            "or use DRY_RUN=true for paper mode.\n"
        )
