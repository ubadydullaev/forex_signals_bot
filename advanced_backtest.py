"""Advanced Strategy historical backtest.

Uses closed candles only, next-bar-open entries, conservative intrabar fills,
matched V6 instruments, and the repository's broker cost table when available.
This is a research backtest only; it never places orders.
"""
from __future__ import annotations

import bisect
import csv
import json
import logging
import math
import os
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import requests

from advanced_analysis import analyze_advanced

# Keep the research universe aligned with v6/config.py.
SYMBOLS = ["XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "BTCUSD", "ETHUSD"]
DUKASCOPY_SYMBOLS = {
    "XAUUSD": "xauusd",
    "XAGUSD": "xagusd",
    "EURUSD": "eurusd",
    "GBPUSD": "gbpusd",
}
TIMEFRAMES = {
    "M30": ("m30", 30 * 60 * 1000, 1000),
    "H1": ("h1", 60 * 60 * 1000, 1000),
    "H4": ("h4", 4 * 60 * 60 * 1000, 700),
    "D1": ("d1", 24 * 60 * 60 * 1000, 500),
}
TEST_TIMEFRAMES = ("M30", "H1")
MAX_TEST_BARS = 900
MAX_HOLD_BARS = 100
MIN_HISTORY = 220
BINANCE_URL = "https://data-api.binance.vision/api/v3/klines"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def _valid_candle(item: dict[str, Any], timestamp: int) -> dict[str, float | int] | None:
    try:
        row = {
            "timestamp": int(timestamp),
            "open": float(item["open"]),
            "high": float(item["high"]),
            "low": float(item["low"]),
            "close": float(item["close"]),
        }
        values = (row["open"], row["high"], row["low"], row["close"])
        if not all(math.isfinite(x) and x > 0 for x in values):
            return None
        if row["high"] < max(row["open"], row["close"], row["low"]):
            return None
        if row["low"] > min(row["open"], row["close"], row["high"]):
            return None
        return row
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def get_crypto_history(symbol: str, interval: str, limit: int) -> list[dict[str, Any]]:
    """Fetch closed Binance spot candles for BTCUSD/ETHUSD."""
    pair = {"BTCUSD": "BTCUSDT", "ETHUSD": "ETHUSDT"}[symbol]

    interval_map = {
        "m30": ("30m", "M30"),
        "h1": ("1h", "H1"),
        "h4": ("4h", "H4"),
        "d1": ("1d", "D1"),
    }

    if interval not in interval_map:
        raise ValueError(f"Noto'g'ri Binance timeframe: {interval}")

    binance_interval, timeframe = interval_map[interval]
    duration_ms = TIMEFRAMES[timeframe][1]

    response = requests.get(
        BINANCE_URL,
        params={
            "symbol": pair,
            "interval": binance_interval,
            "limit": min(limit, 1000),
        },
        timeout=30,
        headers={"User-Agent": "ForexSignalsBot-AdvancedBacktest/2.0"},
    )
    response.raise_for_status()

    payload = response.json()
    if not isinstance(payload, list):
        raise RuntimeError(f"Binance {symbol}: noto'g'ri javob")

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    unique = {}

    for item in payload:
        try:
            ts = int(item[0])

            if ts + duration_ms > now_ms:
                continue

            candle = _valid_candle({
                "open": item[1],
                "high": item[2],
                "low": item[3],
                "close": item[4],
            }, ts)

            if candle:
                unique[ts] = candle

        except (IndexError, TypeError, ValueError, OverflowError):
            continue

    candles = sorted(
        unique.values(),
        key=lambda x: x["timestamp"]
    )

    if len(candles) < MIN_HISTORY:
        raise RuntimeError(
            f"{symbol} {interval}: yopilgan sham yetarli emas ({len(candles)})"
        )

    return candles[-limit:]

def get_dukascopy_history(symbol: str, tf: str, interval: str, limit: int) -> list[dict[str, Any]]:
    instrument = DUKASCOPY_SYMBOLS[symbol]
    duration_ms = TIMEFRAMES[tf][1]
    # Forex trading days are fewer than calendar days; include a generous buffer.
    calendar_days = max(30, math.ceil(limit * duration_ms / 86_400_000 * 1.65) + 5)
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=calendar_days)).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    os.makedirs("download", exist_ok=True)
    filename = f"adv_{instrument}_{interval}_{now.strftime('%Y%m%d%H%M%S%f')}"
    output = os.path.abspath(os.path.join("download", filename + ".json"))
    command = [
        "npx", "--no-install", "dukascopy-node", "-i", instrument,
        "-from", start, "-to", end, "-t", interval,
        "-f", "json", "-dir", os.path.abspath("download"), "-fn", filename,
        "--cache", "--retries", "3",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Dukascopy xatosi")[-1800:]
        raise RuntimeError(detail)
    if not os.path.isfile(output):
        raise RuntimeError("Dukascopy JSON fayli topilmadi")
    with open(output, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, list):
        raise RuntimeError("Dukascopy JSON formati noto'g'ri")

    now_ms = int(now.timestamp() * 1000)
    unique = {}
    for item in raw:
        try:
            ts = int(item["timestamp"])
            if ts + duration_ms > now_ms:
                continue
            candle = _valid_candle(item, ts)
            if candle:
                unique[ts] = candle
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    candles = sorted(unique.values(), key=lambda x: x["timestamp"])
    if len(candles) < MIN_HISTORY:
        raise RuntimeError(f"{symbol} {tf}: sham yetarli emas ({len(candles)})")
    return candles[-limit:]


def get_history(symbol: str, tf: str) -> list[dict[str, Any]]:
    interval, _, limit = TIMEFRAMES[tf]
    if symbol in ("BTCUSD", "ETHUSD"):
        return get_crypto_history(symbol, interval, limit)
    return get_dukascopy_history(symbol, tf, interval, limit)


def higher_timeframes_for(tf: str) -> list[str]:
    return ["H1", "H4", "D1"] if tf == "M30" else ["H4", "D1"]


def make_frame(candles: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(candles).reset_index(drop=True)


def load_costs() -> dict[str, dict[str, float]]:
    path = os.path.join("v6", "broker_costs.csv")
    costs: dict[str, dict[str, float]] = {}
    if not os.path.isfile(path):
        logging.warning("v6/broker_costs.csv topilmadi; natijalar faqat gross R bo'ladi")
        return costs
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                costs[row["symbol"].strip()] = {
                    "spread_price": float(row.get("spread_price") or 0),
                    "slippage_price": float(row.get("slippage_price") or 0),
                    "commission_r": float(row.get("commission_r") or 0),
                }
            except (KeyError, TypeError, ValueError):
                logging.warning("Broker cost qatori o'qilmadi: %s", row)
    return costs


def _net_cost_r(symbol: str, risk: float, costs: dict[str, dict[str, float]]) -> float | None:
    row = costs.get(symbol)
    if row is None or risk <= 0:
        return None
    # CSV spread_price is treated as one full round-trip spread; slippage is per side.
    price_cost = row["spread_price"] + 2.0 * row["slippage_price"]
    return price_cost / risk + row["commission_r"]


def _exit_on_bar(direction: str, bar: dict[str, Any], stop: float, target: float):
    op, hi, lo = float(bar["open"]), float(bar["high"]), float(bar["low"])
    if direction == "BUY":
        if op <= stop:
            return "SL", op  # adverse gap: fill at the worse open
        if op >= target:
            return "TP", target  # conservative target fill, not improved open
        hit_sl, hit_tp = lo <= stop, hi >= target
    else:
        if op >= stop:
            return "SL", op
        if op <= target:
            return "TP", target
        hit_sl, hit_tp = hi >= stop, lo <= target
    # OHLC cannot tell which level was hit first; choose SL when both were touched.
    if hit_sl:
        return "SL", stop
    if hit_tp:
        return "TP", target
    return None


def run_one_backtest(symbol: str, tf: str, histories: dict[str, list[dict[str, Any]]], costs):
    candles = histories.get(tf, [])
    if len(candles) < MIN_HISTORY + 2:
        return []
    duration_ms = TIMEFRAMES[tf][1]
    required = higher_timeframes_for(tf)
    htf_index = {}
    for htf in required:
        htf_candles = histories.get(htf, [])
        htf_duration = TIMEFRAMES[htf][1]
        close_times = [c["timestamp"] + htf_duration for c in htf_candles]
        htf_index[htf] = (htf_candles, close_times)

    first = max(MIN_HISTORY, len(candles) - MAX_TEST_BARS - 1)
    trades = []
    next_free_index = first
    for i in range(first, len(candles) - 1):
        if i < next_free_index:
            continue
        signal_close_time = candles[i]["timestamp"] + duration_ms
        higher = {}
        for htf, (htf_candles, close_times) in htf_index.items():
            end = bisect.bisect_right(close_times, signal_close_time)
            closed = htf_candles[:end]
            if len(closed) >= 60:
                higher[htf] = make_frame(closed)
        try:
            result = analyze_advanced(
                entry_df=make_frame(candles[: i + 1]),
                higher_timeframes=higher,
            )
        except Exception as exc:
            logging.warning("%s %s bar %s tahlil xatosi: %s", symbol, tf, i, exc)
            continue

        direction = result.get("signal")
        stop = result.get("stop_loss")
        target = result.get("take_profit")
        if direction not in ("BUY", "SELL") or stop is None or target is None:
            continue

        entry_bar = candles[i + 1]
        entry = float(entry_bar["open"])
        stop, target = float(stop), float(target)
        # Do not accept a gap that has already invalidated the planned trade.
        if direction == "BUY":
            if not stop < entry < target:
                continue
            risk = entry - stop
        else:
            if not target < entry < stop:
                continue
            risk = stop - entry
        if not math.isfinite(risk) or risk <= 0:
            continue

        outcome, exit_price, exit_index = "TIMEOUT", None, None
        last_index = min(len(candles) - 1, i + MAX_HOLD_BARS)
        for j in range(i + 1, last_index + 1):
            hit = _exit_on_bar(direction, candles[j], stop, target)
            if hit:
                outcome, exit_price = hit
                exit_index = j
                break
        if exit_price is None:
            exit_index = last_index
            exit_price = float(candles[last_index]["close"])

        gross_r = ((exit_price - entry) / risk) if direction == "BUY" else ((entry - exit_price) / risk)
        estimated_cost_r = _net_cost_r(symbol, risk, costs)
        net_r = gross_r - estimated_cost_r if estimated_cost_r is not None else None
        trades.append({
            "symbol": symbol,
            "timeframe": tf,
            "direction": direction,
            "entry_time": entry_bar["timestamp"],
            "exit_time": candles[exit_index]["timestamp"],
            "entry": entry,
            "stop": stop,
            "target": target,
            "exit": float(exit_price),
            "outcome": outcome,
            "risk_price": risk,
            "gross_r": gross_r,
            "estimated_cost_r": estimated_cost_r,
            "net_r": net_r,
            "cost_status": "ESTIMATED" if estimated_cost_r is not None else "UNKNOWN",
        })
        next_free_index = exit_index
    return trades


def max_drawdown(values: list[float]) -> float:
    equity = peak = worst = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def profit_factor(values: list[float]) -> float | None:
    gains = sum(x for x in values if x > 0)
    losses = abs(sum(x for x in values if x < 0))
    if losses == 0:
        return math.inf if gains > 0 else None
    return gains / losses


def _fmt_pf(value):
    if value is None:
        return "N/A"
    return "INF" if math.isinf(value) else f"{value:.2f}"


def print_report(all_trades: list[dict[str, Any]]):
    print("\n" + "=" * 96)
    print("ADVANCED STRATEGY — V6 INSTRUMENTS — EXECUTION-AWARE BACKTEST")
    print("=" * 96)
    if not all_trades:
        print("Savdo topilmadi. Ma'lumot manbalari va strategiya filtrlarini tekshiring.")
        return

    print(f"{'SYMBOL':<9} {'TF':<5} {'N':>5} {'WIN%':>7} {'TP':>5} {'SL':>5} {'TIME':>5} {'GROSS R':>10} {'NET R*':>10}")
    print("-" * 96)
    for symbol in SYMBOLS:
        for tf in TEST_TIMEFRAMES:
            rows = [t for t in all_trades if t["symbol"] == symbol and t["timeframe"] == tf]
            if not rows:
                continue
            wins = sum(t["outcome"] == "TP" for t in rows)
            losses = sum(t["outcome"] == "SL" for t in rows)
            timeouts = sum(t["outcome"] == "TIMEOUT" for t in rows)
            gross = [float(t["gross_r"]) for t in rows]
            net_rows = [t for t in rows if t["net_r"] is not None]
            net = [float(t["net_r"]) for t in net_rows]
            net_label = f"{sum(net):.2f}" if len(net_rows) == len(rows) else "PARTIAL"
            print(f"{symbol:<9} {tf:<5} {len(rows):>5} {wins/len(rows)*100:>6.1f}% {wins:>5} {losses:>5} {timeouts:>5} {sum(gross):>10.2f} {net_label:>10}")

    wins = sum(t["outcome"] == "TP" for t in all_trades)
    gross = [float(t["gross_r"]) for t in all_trades]
    priced = [t for t in all_trades if t["net_r"] is not None]
    net = [float(t["net_r"]) for t in priced]
    print("-" * 96)
    print(f"Jami savdolar: {len(all_trades)}")
    print(f"TP / SL / TIMEOUT: {wins} / {sum(t['outcome']=='SL' for t in all_trades)} / {sum(t['outcome']=='TIMEOUT' for t in all_trades)}")
    print(f"Win rate (TP / barcha savdolar): {wins / len(all_trades) * 100:.2f}%")
    print(f"Gross natija: {sum(gross):.2f}R | Gross PF: {_fmt_pf(profit_factor(gross))} | Gross DD: {max_drawdown(gross):.2f}R")
    if priced:
        print(f"Net natija (xarajati ma'lum {len(priced)}/{len(all_trades)} savdo): {sum(net):.2f}R")
        print(f"Net PF: {_fmt_pf(profit_factor(net))} | Net DD: {max_drawdown(net):.2f}R")
    else:
        print("Net natija: hisoblanmadi — broker xarajatlari yo'q.")
    if len(priced) != len(all_trades):
        print("DIQQAT: xarajatlari noma'lum savdolar net umumiy natijaga qo'shilmadi.")
    print("* Net xarajatlar v6/broker_costs.csv qiymatlariga asoslangan taxmin; broker ijrosi bilan tasdiqlanmagan.")
    print("Crypto ma'lumotlari Binance spot (USDT), broker CFD kotirovkasi bilan farq qilishi mumkin.")
    print("OHLC ichida TP va SL ikkalasi tegsa, konservativ ravishda SL hisoblanadi.")
    print("Bu tarixiy simulyatsiya; real savdoda foyda kafolatlamaydi.")
    os.makedirs("backtest_results", exist_ok=True)
    output = os.path.join("backtest_results", "advanced_trades.csv")
    pd.DataFrame(all_trades).to_csv(output, index=False)
    print(f"CSV: {output}")
    print("=" * 96)


def main():
    logging.info("Advanced execution-aware backtest boshlandi")
    all_trades = []
    costs = load_costs()
    for symbol in SYMBOLS:
        histories = {}
        for tf in TIMEFRAMES:
            try:
                histories[tf] = get_history(symbol, tf)
                logging.info("%s %s: %s yopilgan sham", symbol, tf, len(histories[tf]))
            except Exception as exc:
                logging.warning("%s %s tarix olinmadi: %s", symbol, tf, exc)
        for tf in TEST_TIMEFRAMES:
            if tf not in histories:
                logging.warning("%s %s: test o'tkazilmadi — asosiy tarix yo'q", symbol, tf)
                continue
            try:
                trades = run_one_backtest(symbol, tf, histories, costs)
                all_trades.extend(trades)
                logging.info("%s %s: %s ta savdo", symbol, tf, len(trades))
            except Exception:
                logging.exception("%s %s backtest xatosi", symbol, tf)
    print_report(all_trades)
    logging.info("Advanced backtest yakunlandi")


if __name__ == "__main__":
    main()
