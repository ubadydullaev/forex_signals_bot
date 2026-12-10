
"""50-indicator research engine integration for V6.

Diagnostic only: does not change BUY/SELL/HOLD decisions.
"""

import pandas as pd

from .indicator_engine import calculate_signals


def summarize_indicator_votes(candles):
    if not candles:
        return None

    rows = []

    for candle in candles:
        rows.append({
            "open": float(candle.open),
            "high": float(candle.high),
            "low": float(candle.low),
            "close": float(candle.close),
            "volume": float(getattr(candle, "volume", 0.0) or 0.0),
            "timestamp": pd.to_datetime(
                int(candle.timestamp),
                unit="ms",
                utc=True,
            ),
        })

    data = pd.DataFrame(rows)
    signals = calculate_signals(data)

    if signals.empty:
        return None

    latest = signals.iloc[-1].dropna()

    buy = int((latest == 1).sum())
    sell = int((latest == -1).sum())
    neutral = int((latest == 0).sum())
    available = len(latest)
    unavailable = max(0, 50 - available)

    return (
        f"50 INDICATORS | BUY: {buy} | SELL: {sell} "
        f"| NEUTRAL: {neutral} | N/A: {unavailable}"
    )
  
