
"""V6 historical backtest using the exact live V6 signal engine.

Optimizations:
- Independent symbols run in two worker processes.
- Historical candles are validated once per symbol/timeframe.
- As-of windows use prevalidated candle data to avoid repeated full-window
  closed/timestamp scans.
- Signal engine, indicator rules, MTF rules, SL/TP and trade management
  are intentionally unchanged.
"""

import csv
import logging
import math
import os
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from datetime import datetime, timezone

from .config import SYMBOLS, TIMEFRAMES
from .data_adapter import get_candles, TIMEFRAME_SETTINGS
from .signal_engine import analyze_symbol, MINIMUM_CANDLES
from .validators import validate_market_data, validate_trade


# ============================================================
# SETTINGS
# ============================================================

HISTORY_LIMITS = {
    "M15": 8500,
    "M30": 5250,
    "H1": 3125,
    "H4": 1550,
    "D1": 1100,
}

MIN_HISTORY = MINIMUM_CANDLES
ROLLING_WINDOW = MINIMUM_CANDLES

OUTPUT_DIR = "backtest_results"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "v6_trades.csv")
DIAGNOSTICS_FILE = os.path.join(OUTPUT_DIR, "v6_diagnostics.csv")
HOLD_REASONS_FILE = os.path.join(OUTPUT_DIR, "v6_hold_reasons.csv")

# GitHub-hosted standard runners normally provide 2 vCPU.
# Keep this conservative to avoid memory pressure.
BACKTEST_WORKERS = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(processName)s %(message)s",
)
logger = logging.getLogger("V6_BACKTEST")


# ============================================================
# COMPATIBILITY VALIDATION
# ============================================================

def validate_cached_trade(
    side,
    entry,
    stop_loss,
    take_profit,
    atr_value,
):
    validation = validate_trade(
        side=side,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        atr_value=atr_value,
        minimum_rr=1.5,
    )
    return validation.valid, "; ".join(validation.reasons)


# ============================================================
# DIAGNOSTICS
# ============================================================

def create_diagnostics():
    return {
        "analysis_count": 0,
        "hold_count": 0,
        "buy_signals": 0,
        "sell_signals": 0,
        "accepted_entries": 0,
        "active_trade_block": 0,
        "closed_tp": 0,
        "closed_sl": 0,
        "ambiguous": 0,
        "open_at_end": 0,
        "rejected_drift": 0,
        "rejected_levels": 0,
        "rejected_rr": 0,
        "rejected_invalid": 0,
        "hold_reasons": Counter(),
    }


def record_hold(diagnostics, reason):
    diagnostics["hold_count"] += 1
    reason = str(reason or "HOLD sababi ko'rsatilmagan").strip()
    diagnostics["hold_reasons"][reason] += 1


# ============================================================
# TIME MANAGEMENT
# ============================================================

def candle_close_times(candles, timeframe):
    duration = TIMEFRAME_SETTINGS[timeframe]["duration_ms"]
    return [
        int(candle.timestamp) + duration
        for candle in candles
    ]


def as_of_candles(
    histories,
    close_times,
    signal_close_time,
    prevalidated=False,
):
    """Return the latest 1000 candles closed at the simulated time.

    prevalidated=True is only used by run_symbol_backtest after every
    complete history has passed validate_market_data().
    """

    result = {}

    for timeframe in TIMEFRAMES:
        count = bisect_right(
            close_times[timeframe],
            signal_close_time,
        )

        if count < ROLLING_WINDOW:
            return None

        start = count - ROLLING_WINDOW
        selected = histories[timeframe][start:count]

        if len(selected) != ROLLING_WINDOW:
            return None

        if not prevalidated:
            if not all(candle.is_closed for candle in selected):
                return None

            duration = TIMEFRAME_SETTINGS[timeframe]["duration_ms"]

            if any(
                int(candle.timestamp) + duration > signal_close_time
                for candle in selected
            ):
                return None

        result[timeframe] = selected

    return result


# ============================================================
# TRADE EXECUTION / OUTCOME
# ============================================================

def _candle_hit(candle, side, stop_loss, take_profit):
    low = float(candle.low)
    high = float(candle.high)

    if low > high:
        return "INVALID"

    if side == "BUY":
        sl_hit = low <= stop_loss
        tp_hit = high >= take_profit
    elif side == "SELL":
        sl_hit = high >= stop_loss
        tp_hit = low <= take_profit
    else:
        return "INVALID"

    if sl_hit and tp_hit:
        return "AMBIGUOUS"
    if sl_hit:
        return "SL"
    if tp_hit:
        return "TP"

    return None


def calculate_exit(
    candles,
    start_index,
    side,
    stop_loss,
    take_profit,
):
    """Scan forward without guessing SL/TP order inside one candle."""

    if (
        not candles
        or start_index < 0
        or start_index >= len(candles)
    ):
        return {
            "outcome": "OPEN",
            "exit_price": None,
            "exit_index": None,
        }

    for index in range(start_index, len(candles)):
        candle = candles[index]
        outcome = _candle_hit(
            candle,
            side,
            stop_loss,
            take_profit,
        )

        if outcome in ("TP", "SL", "AMBIGUOUS", "INVALID"):
            if outcome == "TP":
                exit_price = take_profit
            elif outcome == "SL":
                exit_price = stop_loss
            else:
                exit_price = None

            return {
                "outcome": outcome,
                "exit_price": exit_price,
                "exit_index": index,
            }

    return {
        "outcome": "OPEN",
        "exit_price": None,
        "exit_index": None,
    }


def calculate_r(entry, exit_price, stop_loss, side):
    values = (entry, exit_price, stop_loss)

    if not all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        for value in values
    ):
        return None

    if side == "BUY":
        risk = entry - stop_loss
        reward = exit_price - entry
    elif side == "SELL":
        risk = stop_loss - entry
        reward = entry - exit_price
    else:
        return None

    if risk <= 0:
        return None

    value = reward / risk
    return value if math.isfinite(value) else None


# ============================================================
# PERFORMANCE METRICS
# ============================================================

def max_drawdown(r_values):
    equity = 0.0
    peak = 0.0
    worst = 0.0

    for value in r_values:
        equity += value
        peak = max(peak, equity)
        worst = min(worst, equity - peak)

    return worst


def profit_factor(r_values):
    gross_profit = sum(value for value in r_values if value > 0)
    gross_loss = abs(sum(value for value in r_values if value < 0))

    if gross_loss == 0:
        return float("inf") if gross_profit > 0 else 0.0

    return gross_profit / gross_loss


# ============================================================
# SIGNAL / TRADE HELPERS
# ============================================================

def _signal_timestamp(candle):
    return datetime.fromtimestamp(
        int(candle.timestamp) / 1000,
        tz=timezone.utc,
    ).isoformat()


def _new_trade_from_result(result, signal_candle, index):
    signal = result.signal

    values = (
        signal.entry,
        signal.stop_loss,
        signal.take_profit,
        signal.risk_reward,
    )

    if not all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
        for value in values
    ):
        return None

    side = str(signal.side).upper()

    if side not in ("BUY", "SELL"):
        return None

    entry = float(signal.entry)
    stop_loss = float(signal.stop_loss)
    take_profit = float(signal.take_profit)

    if side == "BUY":
        if not stop_loss < entry < take_profit:
            return None
    else:
        if not take_profit < entry < stop_loss:
            return None

    rr = float(signal.risk_reward)

    if (
        rr < 1.5
        and not math.isclose(
            rr,
            1.5,
            rel_tol=1e-10,
            abs_tol=1e-12,
        )
    ):
        return None

    return {
        "symbol": signal.symbol,
        "timeframe": str(signal.timeframe),
        "side": side,
        "signal_index": index,
        "signal_time": _signal_timestamp(signal_candle),
        "entry_time": _signal_timestamp(signal_candle),
        "entry": entry,
        "reference_entry": entry,
        "entry_drift_r": 0.0,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "risk_reward": rr,
        "technical_score": float(
            getattr(signal, "confidence", 0.0) or 0.0
        ),
        "trend": str(getattr(result, "trend", "UNKNOWN")),
        "strength": float(getattr(result, "strength", 0.0) or 0.0),
    }


def _close_trade(trade, outcome, candle, index):
    trade["outcome"] = outcome
    trade["exit_index"] = index
    trade["exit_time"] = _signal_timestamp(candle)

    if outcome == "TP":
        trade["exit_price"] = trade["take_profit"]
    elif outcome == "SL":
        trade["exit_price"] = trade["stop_loss"]
    else:
        trade["exit_price"] = ""

    if outcome in ("TP", "SL"):
        r_value = calculate_r(
            trade["entry"],
            trade["exit_price"],
            trade["stop_loss"],
            trade["side"],
        )
        trade["r_multiple"] = (
            round(r_value, 4)
            if r_value is not None
            else ""
        )
    else:
        trade["r_multiple"] = ""


# ============================================================
# SINGLE SYMBOL BACKTEST — EXACT LIVE ENGINE
# ============================================================

def run_symbol_backtest(symbol, histories):
    diagnostics = create_diagnostics()
    m15 = histories.get("M15", [])

    # Validate each complete timeframe history once.
    for timeframe in TIMEFRAMES:
        candles = histories.get(timeframe, [])

        validation = validate_market_data(
            candles,
            minimum_candles=MIN_HISTORY,
        )

        if not validation.valid:
            logger.error(
                "%s %s data validation failed: %s",
                symbol,
                timeframe,
                "; ".join(validation.reasons[:5]),
            )
            diagnostics["rejected_invalid"] += 1
            return [], diagnostics

    # Timestamp arrays are built once and reused for all M15 decisions.
    close_times = {
        timeframe: candle_close_times(
            histories[timeframe],
            timeframe,
        )
        for timeframe in TIMEFRAMES
    }

    completed_trades = []
    active_trades = {}

    first_eligible_index = MIN_HISTORY - 1
    total_steps = max(0, len(m15) - first_eligible_index)

    logger.info(
        "%s: exact live engine simulation started | "
        "M15 candles=%s | analysis points=%s",
        symbol,
        len(m15),
        total_steps,
    )

    for index in range(first_eligible_index, len(m15)):
        current_candle = m15[index]

        # 1) Monitor trades opened on earlier M15 candles.
        for strategy_timeframe, trade in list(active_trades.items()):
            if index <= trade["signal_index"]:
                continue

            outcome = _candle_hit(
                current_candle,
                trade["side"],
                trade["stop_loss"],
                trade["take_profit"],
            )

            if outcome == "INVALID":
                diagnostics["rejected_invalid"] += 1
                continue

            if outcome is None:
                continue

            _close_trade(
                trade,
                outcome,
                current_candle,
                index,
            )
            completed_trades.append(trade)
            active_trades.pop(strategy_timeframe, None)

            if outcome == "TP":
                diagnostics["closed_tp"] += 1
            elif outcome == "SL":
                diagnostics["closed_sl"] += 1
            elif outcome == "AMBIGUOUS":
                diagnostics["ambiguous"] += 1

        # 2) Build as-of windows.
        signal_close_time = close_times["M15"][index]

        candles_by_timeframe = as_of_candles(
            histories,
            close_times,
            signal_close_time,
            prevalidated=True,
        )

        if candles_by_timeframe is None:
            continue

        diagnostics["analysis_count"] += 1

        # Progress log every 250 M15 analysis points.
        completed_steps = index - first_eligible_index + 1

        if completed_steps % 250 == 0:
            percent = (
                completed_steps / total_steps * 100
                if total_steps
                else 100.0
            )
            logger.info(
                "[BACKTEST PROGRESS] %s | %s/%s | %.1f%% | "
                "entries=%s | holds=%s",
                symbol,
                completed_steps,
                total_steps,
                percent,
                diagnostics["accepted_entries"],
                diagnostics["hold_count"],
            )

        # 3) Exact production signal engine.
        try:
            batch = analyze_symbol(
                symbol,
                candles_by_timeframe,
            )
            results = list(batch)

        except Exception:
            diagnostics["rejected_invalid"] += 1
            logger.exception(
                "%s M15 index %s: live signal engine analysis error",
                symbol,
                index,
            )
            continue

        # 4) Process every result returned by the live engine.
        for result in results:
            signal = result.signal
            side = str(signal.side).upper()

            if side == "HOLD":
                record_hold(diagnostics, signal.reason)
                continue

            if side == "BUY":
                diagnostics["buy_signals"] += 1
            elif side == "SELL":
                diagnostics["sell_signals"] += 1
            else:
                diagnostics["rejected_invalid"] += 1
                continue

            strategy_timeframe = str(signal.timeframe)

            # One active trade per symbol + strategy timeframe.
            if strategy_timeframe in active_trades:
                diagnostics["active_trade_block"] += 1
                continue

            trade = _new_trade_from_result(
                result,
                current_candle,
                index,
            )

            if trade is None:
                diagnostics["rejected_levels"] += 1
                continue

            active_trades[strategy_timeframe] = trade
            diagnostics["accepted_entries"] += 1

    # 5) Trades still open at the end are not wins or losses.
    for trade in active_trades.values():
        trade["outcome"] = "OPEN_AT_END"
        trade["exit_time"] = ""
        trade["exit_price"] = ""
        trade["r_multiple"] = ""
        diagnostics["open_at_end"] += 1
        completed_trades.append(trade)

    logger.info(
        "[BACKTEST OK] %s | analyses=%s | entries=%s | TP=%s | SL=%s | "
        "AMBIGUOUS=%s | OPEN=%s",
        symbol,
        diagnostics["analysis_count"],
        diagnostics["accepted_entries"],
        diagnostics["closed_tp"],
        diagnostics["closed_sl"],
        diagnostics["ambiguous"],
        diagnostics["open_at_end"],
    )

    return completed_trades, diagnostics


# ============================================================
# PARALLEL DATA LOADING
# ============================================================

def fetch_one(task):
    symbol, timeframe, limit = task

    candles = get_candles(
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )

    return symbol, timeframe, candles


def load_all_histories():
    tasks = [
        (symbol, timeframe, HISTORY_LIMITS[timeframe])
        for symbol in SYMBOLS
        for timeframe in TIMEFRAMES
    ]

    histories = {
        symbol: {}
        for symbol in SYMBOLS
    }

    logger.info("Historical data loading with 5 workers")

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {
            executor.submit(fetch_one, task): task
            for task in tasks
        }

        for future in as_completed(futures):
            symbol, timeframe, _ = futures[future]

            try:
                result_symbol, result_tf, candles = future.result()

                histories[result_symbol][result_tf] = candles

                logger.info(
                    "[DATA OK] %s %s: %s candles | source=%s",
                    result_symbol,
                    result_tf,
                    len(candles),
                    candles[-1].source if candles else "none",
                )

            except Exception:
                logger.exception(
                    "[DATA ERROR] %s %s",
                    symbol,
                    timeframe,
                )

    ready = {}

    for symbol, data in histories.items():
        if all(tf in data for tf in TIMEFRAMES):
            ready[symbol] = data
        else:
            missing = [
                tf for tf in TIMEFRAMES
                if tf not in data
            ]
            logger.error(
                "%s: incomplete historical data; missing=%s",
                symbol,
                ",".join(missing),
            )

    return ready


# ============================================================
# PROCESS WORKER
# ============================================================

def _run_symbol_worker(task):
    """Top-level function so ProcessPoolExecutor can pickle it."""
    symbol, histories = task
    return symbol, run_symbol_backtest(symbol, histories)


# ============================================================
# SAVE REPORTS
# ============================================================

def save_trades(trades):
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    resolved = [
        trade for trade in trades
        if trade.get("outcome") in ("TP", "SL")
        and isinstance(trade.get("r_multiple"), (int, float))
    ]

    fields = [
        "symbol",
        "timeframe",
        "side",
        "signal_time",
        "entry_time",
        "exit_time",
        "reference_entry",
        "entry",
        "entry_drift_r",
        "stop_loss",
        "take_profit",
        "exit_price",
        "risk_reward",
        "outcome",
        "r_multiple",
        "technical_score",
    ]

    with open(
        OUTPUT_FILE,
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fields,
        )
        writer.writeheader()

        for trade in resolved:
            writer.writerow({
                field: trade.get(field, "")
                for field in fields
            })

    logger.info(
        "Resolved trades saved: %s TP/SL rows to %s",
        len(resolved),
        OUTPUT_FILE,
    )


def save_diagnostics(all_diagnostics):
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    fields = [
        "symbol",
        "analysis_count",
        "hold_count",
        "buy_signals",
        "sell_signals",
        "accepted_entries",
        "active_trade_block",
        "closed_tp",
        "closed_sl",
        "ambiguous",
        "open_at_end",
        "rejected_drift",
        "rejected_levels",
        "rejected_rr",
        "rejected_invalid",
    ]

    with open(
        DIAGNOSTICS_FILE,
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=fields,
        )
        writer.writeheader()

        for symbol, data in sorted(all_diagnostics.items()):
            row = {
                key: data.get(key, 0)
                for key in fields
                if key != "symbol"
            }
            row["symbol"] = symbol
            writer.writerow(row)

    with open(
        HOLD_REASONS_FILE,
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["symbol", "reason", "count"],
        )
        writer.writeheader()

        for symbol, data in sorted(all_diagnostics.items()):
            for reason, count in data["hold_reasons"].most_common():
                writer.writerow({
                    "symbol": symbol,
                    "reason": reason,
                    "count": count,
                })


# ============================================================
# REPORT
# ============================================================

def print_report(trades):
    print("\n" + "=" * 88)
    print("V6 HISTORICAL BACKTEST — EXACT LIVE SIGNAL ENGINE")
    print("=" * 88)

    resolved = [
        trade for trade in trades
        if trade.get("outcome") in ("TP", "SL")
        and isinstance(trade.get("r_multiple"), (int, float))
    ]

    if not resolved:
        print("Yakunlangan TP/SL savdolar topilmadi.")
        print("AMBIGUOUS va OPEN savdolar foyda/zararga qo'shilmaydi.")
        return

    groups = {}

    for trade in resolved:
        groups.setdefault(trade["symbol"], []).append(trade)

    print(
        f"{'SYMBOL':<10} {'N':>5} {'WIN%':>8} {'TP':>5} {'SL':>5} "
        f"{'TOTAL R':>10} {'AVG R':>9} {'MAX DD':>9}"
    )
    print("-" * 88)

    for symbol, items in sorted(groups.items()):
        values = [
            float(item["r_multiple"])
            for item in items
        ]
        wins = sum(
            item["outcome"] == "TP"
            for item in items
        )
        losses = sum(
            item["outcome"] == "SL"
            for item in items
        )

        print(
            f"{symbol:<10} {len(items):>5} "
            f"{wins / len(items) * 100:>7.2f}% "
            f"{wins:>5} {losses:>5} "
            f"{sum(values):>10.2f} "
            f"{sum(values) / len(values):>9.3f} "
            f"{max_drawdown(values):>9.2f}"
        )

    values = [
        float(item["r_multiple"])
        for item in resolved
    ]
    wins = sum(
        item["outcome"] == "TP"
        for item in resolved
    )

    print("-" * 88)
    print("YAKUNLANGAN TP/SL:", len(resolved))
    print("WIN RATE:", f"{wins / len(resolved) * 100:.2f}%")
    print("JAMI R:", f"{sum(values):.2f}")
    print("O'RTACHA R:", f"{sum(values) / len(values):.3f}")
    print("MAX DRAWDOWN:", f"{max_drawdown(values):.2f}R")
    print("PROFIT FACTOR:", f"{profit_factor(values):.3f}")
    print("=" * 88)


def print_diagnostics(all_diagnostics):
    print("\n" + "=" * 88)
    print("V6 LIVE-ENGINE BACKTEST DIAGNOSTICS")
    print("=" * 88)

    labels = (
        ("analysis_count", "Tahlil qilingan M15 yopilishlari"),
        ("hold_count", "HOLD natijalari"),
        ("buy_signals", "BUY nomzodlari"),
        ("sell_signals", "SELL nomzodlari"),
        ("accepted_entries", "Qabul qilingan kirishlar"),
        ("active_trade_block", "Ochiq trade sabab bloklangan signal"),
        ("closed_tp", "TP"),
        ("closed_sl", "SL"),
        ("ambiguous", "AMBIGUOUS — TP/SL tartibi noma'lum"),
        ("open_at_end", "Test oxirida ochiq qolgan trade"),
        ("rejected_levels", "Noto'g'ri signal darajalari"),
        ("rejected_invalid", "Boshqa xatolar"),
    )

    for symbol, data in sorted(all_diagnostics.items()):
        print(f"\n[{symbol}]")

        for key, label in labels:
            print(f"{label}: {data.get(key, 0)}")

        if data["hold_reasons"]:
            print("ENG KO'P HOLD SABABLARI:")

            for reason, count in data["hold_reasons"].most_common(8):
                print(f"  {count:>5}x | {reason}")

    print("=" * 88)
    print("Eslatma: kirish signal shamining yopilish narxida modellashtirilgan.")
    print("Spread, komissiya va slippage v6.cost_report.py orqali alohida baholanadi.")
    print("Tarixiy natija kelajakdagi foydani kafolatlamaydi.")


# ============================================================
# MAIN
# ============================================================

def main():
    logger.info("V6 EXACT LIVE-ENGINE BACKTEST STARTED")
    logger.info("Symbols: %s", SYMBOLS)
    logger.info("Timeframes: %s", TIMEFRAMES)
    logger.info("Rolling window per timeframe: %s", ROLLING_WINDOW)
    logger.info("History limits: %s", HISTORY_LIMITS)
    logger.info("Backtest process workers: %s", BACKTEST_WORKERS)

    all_trades = []
    all_diagnostics = {}

    histories_by_symbol = load_all_histories()

    available_symbols = [
        symbol
        for symbol in SYMBOLS
        if symbol in histories_by_symbol
    ]

    # Process symbols concurrently. Each symbol's internal chronological
    # simulation remains sequential and unchanged.
    results_by_symbol = {}

    if available_symbols:
        worker_count = min(
            BACKTEST_WORKERS,
            len(available_symbols),
        )

        logger.info(
            "Starting parallel symbol backtest: %s workers",
            worker_count,
        )

        tasks = [
            (symbol, histories_by_symbol[symbol])
            for symbol in available_symbols
        ]

        with ProcessPoolExecutor(
            max_workers=worker_count
        ) as executor:
            futures = {
                executor.submit(
                    _run_symbol_worker,
                    task,
                ): task[0]
                for task in tasks
            }

            for future in as_completed(futures):
                symbol = futures[future]

                try:
                    result_symbol, output = future.result()
                    trades, diagnostics = output

                    results_by_symbol[result_symbol] = (
                        trades,
                        diagnostics,
                    )

                    logger.info(
                        "[SYMBOL COMPLETE] %s | trades=%s | analyses=%s",
                        result_symbol,
                        len(trades),
                        diagnostics["analysis_count"],
                    )

                except Exception:
                    logger.exception(
                        "[BACKTEST PROCESS ERROR] %s",
                        symbol,
                    )
                    results_by_symbol[symbol] = (
                        [],
                        create_diagnostics(),
                    )
                    results_by_symbol[symbol][1]["rejected_invalid"] += 1

    # Preserve the configured symbol order in CSV/report output.
    for symbol in SYMBOLS:
        if symbol not in histories_by_symbol:
            all_diagnostics[symbol] = create_diagnostics()
            continue

        trades, diagnostics = results_by_symbol.get(
            symbol,
            ([], create_diagnostics()),
        )

        all_trades.extend(trades)
        all_diagnostics[symbol] = diagnostics

    save_trades(all_trades)
    save_diagnostics(all_diagnostics)

    print_report(all_trades)
    print_diagnostics(all_diagnostics)

    logger.info("V6 EXACT LIVE-ENGINE BACKTEST FINISHED")


if __name__ == "__main__":
    main()
