
"""V6 50-indicator ensemble gate.

A signal is allowed only when enough independent indicator groups
agree. This module filters existing signals; it never creates trades.
"""

import pandas as pd

from .indicator_engine import calculate_signals
from .indicator_registry import INDICATORS, INDICATOR_NAMES


MIN_AVAILABLE_INDICATORS = 30
MIN_ACTIVE_GROUPS = 4
MIN_AGREEING_GROUPS = 4
MIN_GROUP_AGREEMENT = 0.65

# Risk indicators are filters, not directional votes.
EXCLUDED_GROUPS = {"Risk"}


def evaluate_vote_row(row):
    missing = set(INDICATOR_NAMES) - set(row.index)
    if missing:
        raise ValueError(
            f"Missing indicator columns: {sorted(missing)}"
        )

    available = 0
    group_votes = {}

    for name, group in INDICATORS:
        value = row[name]

        if pd.isna(value):
            continue

        value = float(value)

        if value not in (-1.0, 0.0, 1.0):
            raise ValueError(
                f"Invalid vote for {name}: {value}"
            )

        available += 1

        if group in EXCLUDED_GROUPS:
            continue

        group_votes.setdefault(group, []).append(int(value))

    directional_groups = {}

    for group, votes in group_votes.items():
        buy = sum(value == 1 for value in votes)
        sell = sum(value == -1 for value in votes)

        if buy > sell:
            directional_groups[group] = 1
        elif sell > buy:
            directional_groups[group] = -1
        else:
            directional_groups[group] = 0

    active = {
        group: direction
        for group, direction in directional_groups.items()
        if direction != 0
    }

    buy_groups = sum(value == 1 for value in active.values())
    sell_groups = sum(value == -1 for value in active.values())
    active_count = len(active)

    if buy_groups > sell_groups:
        direction = "BUY"
        agreeing = buy_groups
    elif sell_groups > buy_groups:
        direction = "SELL"
        agreeing = sell_groups
    else:
        direction = "HOLD"
        agreeing = 0

    agreement = (
        agreeing / active_count
        if active_count
        else 0.0
    )

    confirmed = (
        available >= MIN_AVAILABLE_INDICATORS
        and active_count >= MIN_ACTIVE_GROUPS
        and agreeing >= MIN_AGREEING_GROUPS
        and agreement >= MIN_GROUP_AGREEMENT
        and direction in ("BUY", "SELL")
    )

    return {
        "confirmed": confirmed,
        "direction": direction if confirmed else "HOLD",
        "available": available,
        "active_groups": active_count,
        "buy_groups": buy_groups,
        "sell_groups": sell_groups,
        "agreeing_groups": agreeing,
        "agreement": round(agreement, 4),
        "group_votes": directional_groups,
    }


def evaluate_candles(candles):
    if not candles:
        raise ValueError("Candle list is empty")

    rows = []

    for candle in candles:
        if not getattr(candle, "is_closed", False):
            raise ValueError("Unclosed candle passed to ensemble")

        rows.append({
            "open": float(candle.open),
            "high": float(candle.high),
            "low": float(candle.low),
            "close": float(candle.close),
            "volume": float(candle.volume),
            "timestamp": pd.to_datetime(
                int(candle.timestamp),
                unit="ms",
                utc=True,
            ),
        })

    signals = calculate_signals(pd.DataFrame(rows))

    if signals.empty:
        raise ValueError("Indicator engine returned no rows")

    return evaluate_vote_row(signals.iloc[-1])


def _format_diagnostics(vote):
    groups = vote["group_votes"]

    group_text = ", ".join(
        f"{name}:{'BUY' if value == 1 else 'SELL' if value == -1 else 'NEUTRAL'}"
        for name, value in sorted(groups.items())
    ) or "none"

    return (
        f"50I available={vote['available']}/50; "
        f"BUY groups={vote['buy_groups']}; "
        f"SELL groups={vote['sell_groups']}; "
        f"agreement={vote['agreement']:.0%}; "
        f"groups=[{group_text}]"
    )


def apply_ensemble_filter(results, candles):
    """Convert unconfirmed BUY/SELL results to HOLD."""
    try:
        vote = evaluate_candles(candles)
        diagnostics = _format_diagnostics(vote)
    except Exception as error:
        vote = {
            "confirmed": False,
            "direction": "HOLD",
        }
        diagnostics = f"50I calculation failed: {error}"

    for result in results:
        signal = result.signal

        if signal.side not in ("BUY", "SELL"):
            signal.reason = (
                f"{signal.reason} | {diagnostics}"
                if signal.reason else diagnostics
            )
            continue

        allowed = (
            vote["confirmed"]
            and signal.side == vote["direction"]
        )

        if not allowed:
            old_side = signal.side
            signal.side = "HOLD"
            signal.entry = None
            signal.stop_loss = None
            signal.take_profit = None
            signal.risk_reward = None
            signal.confidence = 0.0

            reason = (
                f"50I GATE BLOCKED {old_side}: "
                f"{diagnostics}"
            )
            signal.reason = (
                f"{signal.reason} | {reason}"
                if signal.reason else reason
            )
            result.reasons = tuple(result.reasons) + (reason,)

        else:
            reason = f"50I GATE PASSED: {diagnostics}"
            signal.reason = (
                f"{signal.reason} | {reason}"
                if signal.reason else reason
            )
            result.reasons = tuple(result.reasons) + (reason,)

    return results
          
