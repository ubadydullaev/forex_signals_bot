"""V6 trade performance statistics.

OHLC-based estimates, not broker-executed returns.
"""

from collections import defaultdict


def _new_bucket():
    return {
        "tp": 0,
        "sl": 0,
        "ambiguous": 0,
        "open": 0,
        "r_values": [],
    }


def _to_float(value):
    try:
        result = float(value)
        return result if result == result else None
    except (TypeError, ValueError, OverflowError):
        return None


def _add_trade(bucket, trade):
    outcome = str(trade.get("outcome") or "").upper()

    if outcome == "TP":
        bucket["tp"] += 1
    elif outcome == "SL":
        bucket["sl"] += 1
    elif outcome == "AMBIGUOUS":
        bucket["ambiguous"] += 1
    else:
        if str(trade.get("status", "OPEN")).upper() != "CLOSED":
            bucket["open"] += 1
        return

    entry = _to_float(trade.get("entry"))
    stop = _to_float(trade.get("stop_loss"))
    target = _to_float(trade.get("take_profit"))

    if entry is None or stop is None or target is None:
        return

    risk = abs(entry - stop)
    if risk <= 0:
        return

    if outcome == "TP":
        bucket["r_values"].append(abs(target - entry) / risk)
    elif outcome == "SL":
        bucket["r_values"].append(-1.0)


def _finish(bucket):
    tp = bucket["tp"]
    sl = bucket["sl"]
    decisive = tp + sl
    values = bucket["r_values"]

    return {
        "tp": tp,
        "sl": sl,
        "ambiguous": bucket["ambiguous"],
        "open": bucket["open"],
        "decisive": decisive,
        "resolved": decisive + bucket["ambiguous"],
        "win_rate": tp / decisive * 100 if decisive else None,
        "average_r": sum(values) / len(values) if values else None,
    }


def summarize_trade_performance(state):
    trades = state.get("open_trades", {}) if isinstance(state, dict) else {}

    if not isinstance(trades, dict):
        trades = {}

    total = _new_bucket()
    by_symbol = defaultdict(_new_bucket)
    by_timeframe = defaultdict(_new_bucket)

    for trade in trades.values():
        if not isinstance(trade, dict):
            continue

        symbol = str(trade.get("symbol") or "UNKNOWN")
        timeframe = str(trade.get("timeframe") or "UNKNOWN")

        _add_trade(total, trade)
        _add_trade(by_symbol[symbol], trade)
        _add_trade(by_timeframe[timeframe], trade)

    return {
        "total": _finish(total),
        "by_symbol": {
            key: _finish(value)
            for key, value in sorted(by_symbol.items())
        },
        "by_timeframe": {
            key: _finish(value)
            for key, value in sorted(by_timeframe.items())
        },
    }


def _format_bucket(label, bucket):
    win = (
        f"{bucket['win_rate']:.1f}%"
        if bucket["win_rate"] is not None else "N/A"
    )
    avg_r = (
        f"{bucket['average_r']:+.2f}R"
        if bucket["average_r"] is not None else "N/A"
    )

    return (
        f"{label}: TP={bucket['tp']} "
        f"SL={bucket['sl']} "
        f"AMBIGUOUS={bucket['ambiguous']} "
        f"OPEN={bucket['open']} "
        f"WinRate={win} AvgR={avg_r}"
    )


def format_trade_performance_report(state):
    report = summarize_trade_performance(state)

    lines = [
        "V6 TRADE PERFORMANCE — OHLC ESTIMATE",
        _format_bucket("TOTAL", report["total"]),
        "WinRate faqat TP/SL bo'yicha hisoblanadi.",
        "AMBIGUOUS natijalar WinRate hisobiga kirmaydi.",
        "AvgR rejalashtirilgan Entry/SL/TP masofasidan hisoblanadi.",
        "Spread, komissiya va slippage hisobga olinmagan.",
        "Bu broker ijrosi yoki foyda kafolati emas.",
        "",
        "BY SYMBOL:",
    ]

    if report["by_symbol"]:
        for name, bucket in report["by_symbol"].items():
            lines.append(_format_bucket(name, bucket))
    else:
        lines.append("Hozircha trade mavjud emas.")

    lines.append("")
    lines.append("BY TIMEFRAME:")

    if report["by_timeframe"]:
        for name, bucket in report["by_timeframe"].items():
            lines.append(_format_bucket(name, bucket))
    else:
        lines.append("Hozircha trade mavjud emas.")

    return "\n".join(lines)
