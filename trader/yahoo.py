"""Yahoo Finance candles for stocks/commodities (display only, not tradable here)."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

ALIASES = {
    "GOLD": "GC=F",
    "XAU": "GC=F",
    "XAUUSD": "GC=F",
    "SILVER": "SI=F",
    "OIL": "CL=F",
    "SPX": "^GSPC",
    "NASDAQ": "^IXIC",
}


def resolve(ticker: str) -> str:
    return ALIASES.get(ticker.strip().upper(), ticker.strip())


def fetch_candles(
    ticker: str, interval: str = "1h", range_: str = "1mo"
) -> tuple[list[dict], dict]:
    symbol = resolve(ticker)
    query = urllib.parse.urlencode({"interval": interval, "range": range_})
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(symbol)}?{query}"
    )
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.load(response)

    result = data["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = result["indicators"]["quote"][0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []

    candles: list[dict] = []
    for i, stamp in enumerate(timestamps):
        if i >= len(closes):
            break
        o, h, l, c = opens[i], highs[i], lows[i], closes[i]
        if o is None or h is None or l is None or c is None:
            continue
        candles.append(
            {
                "time": int(stamp),
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
            }
        )
    return candles, result.get("meta", {})
