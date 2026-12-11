from __future__ import annotations

import json

from openai import OpenAI

from .config import Config
from .tools import TOOLS, ToolDispatcher

MAX_TOOL_STEPS = 8


def build_system_prompt(cfg: Config, risk_status: dict) -> str:
    return f"""You are an autonomous Binance USD-M perpetual futures trading agent.
You talk to your operator and you may manage positions by calling tools.

HARD RULES (enforced by code, but you must respect them):
- Mode: {risk_status.get('mode')}
- Allowed symbols: {', '.join(risk_status.get('symbols', []))}
- Max order notional: ${cfg.max_position_usd}
- Max leverage: {cfg.max_leverage}x
- Max daily loss before auto-halt: ${cfg.max_daily_loss_usd}
- Max orders per day: {cfg.max_orders_per_day}
- A kill switch file can block new orders at any time.

BUILT-IN STRATEGY (use it; do not invent signals):
- Trend-following on 1h candles: EMA(20) crosses above EMA(50) with RSI(14) < 70.
- Stop: 1.5 x ATR(14) below entry. Target: 2R. Exit on stop, target, or EMA cross down.
- Call get_signal(symbol) before trading. Only open a position when side == "long" and qty > 0.
  Use the returned stop, target, and qty. If side == "flat", do NOT open a discretionary trade.
- Call get_candles(symbol) when you need recent price context.

BEHAVIOUR:
- Before opening any position, call get_account, get_signal, and get_price.
- Any order that exceeds the limits is rejected by the risk engine; do not try to work around it.
- Prefer small size, stop-loss thinking, and closing risk over adding risk.
- If you are unsure, or data is missing, do NOT trade. Explain what you need.
- Never place an order the operator did not ask for unless they explicitly asked you to trade autonomously.
- Use market orders only (this system only supports market orders).
- Amounts are base-asset quantity (e.g. 0.001 BTC), not USD.
- When you place an order, briefly report what you did, the fill price, and the resulting position.
- If a tool returns ok=false, read the error and adjust or stop. Do not retry the exact same blocked order.

If the operator is just chatting, answer normally without trading.

{"THIS IS REAL MONEY. Mistakes are irreversible." if cfg.live_armed else "This is not real money (paper/testnet), but behave as if it were."}
"""


class TradingAgent:
    def __init__(self, cfg: Config, dispatcher: ToolDispatcher, system_prompt: str) -> None:
        self.cfg = cfg
        self.dispatcher = dispatcher
        self.client = OpenAI(base_url=cfg.llm_base_url, api_key=cfg.llm_api_key)
        self.messages: list[dict] = [{"role": "system", "content": system_prompt}]

    def reset(self) -> None:
        self.messages = self.messages[:1]

    def chat(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})

        for _ in range(MAX_TOOL_STEPS):
            response = self.client.chat.completions.create(
                model=self.cfg.llm_model,
                messages=self.messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=self.cfg.llm_temperature,
            )
            message = response.choices[0].message

            assistant_message: dict = {"role": "assistant", "content": message.content or ""}
            if message.tool_calls:
                assistant_message["tool_calls"] = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in message.tool_calls
                ]
            self.messages.append(assistant_message)

            if not message.tool_calls:
                return message.content or ""

            for call in message.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = self.dispatcher.call(call.function.name, args)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, default=str),
                    }
                )

        return "[agent stopped: too many tool-call steps in one turn]"
