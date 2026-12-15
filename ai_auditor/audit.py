#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KELAJAK SARI — FREE FOREX AUDITOR
Read-only auditor. Live bot strategiyasini o'zgartirmaydi.

Tekshiradi:
- Kelajak sari saqlangan signallari
- TP1 / TP2 / TP3 / SL natijalari
- TP1 dan keyingi SL holatlari
- Instrument va timeframe statistikasi
- Signal diagnostika indikatorlari
- Bot strategiyasi konfiguratsiyasi
- Signal tracker xavfsizlik holatlari

Bu versiya mustaqil tarixiy backtest bajarmaydi.
"""

import ast
import json
import os
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "ai_auditor" / "reports"

STATE_FILE = ROOT / "kelajak_sari_state.json"
BOT_FILE = ROOT / "bot_v4.py"
TRACKER_FILE = ROOT / "signal_tracker.py"

BOT_NAME = "KELAJAK SARI"


def load_json(path):
    if not path.exists():
        return None, f"{path.name} topilmadi"

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            return None, f"{path.name}: JSON obyekt emas"

        return data, None

    except Exception as exc:
        return None, f"{path.name} o'qilmadi: {exc}"


def safe_float(value):
    try:
        number = float(value)

        if number != number or abs(number) == float("inf"):
            return None

        return number

    except (TypeError, ValueError, OverflowError):
        return None


def get_hit_tps(trade):
    result = set()

    values = trade.get("hit_tps", [])

    if not isinstance(values, (list, tuple, set)):
        return result

    for value in values:
        try:
            number = int(value)

            if number > 0:
                result.add(number)

        except (TypeError, ValueError):
            continue

    return result


def new_bucket():
    return {
        "total": 0,
        "tp1": 0,
        "tp2": 0,
        "tp3": 0,
        "sl_before_tp1": 0,
        "sl_after_tp1": 0,
        "open": 0,
        "ambiguous": 0,
        "other": 0,
    }


def classify_trade(trade):
    """
    TP1 ga yetgan signal keyinchalik SL bo'lsa ham
    TP1 muvaffaqiyati hisoblanadi.
    """

    hits = get_hit_tps(trade)

    status = str(
        trade.get("status", "OPEN")
    ).upper()

    if (
        1 in hits
        or status in (
            "TP1_HIT",
            "TP2_HIT",
            "TP3_HIT",
        )
    ):
        return "tp1"

    if status == "SL_HIT":
        return "sl_before_tp1"

    if status == "AMBIGUOUS":
        return "ambiguous"

    if status == "OPEN":
        return "open"

    return "other"


def add_trade(bucket, trade):
    bucket["total"] += 1

    result = classify_trade(trade)

    if result == "tp1":
        bucket["tp1"] += 1

        hits = get_hit_tps(trade)
        status = str(
            trade.get("status", "")
        ).upper()

        if 2 in hits or status in (
            "TP2_HIT",
            "TP3_HIT",
        ):
            bucket["tp2"] += 1

        if 3 in hits or status == "TP3_HIT":
            bucket["tp3"] += 1

        if status == "SL_HIT":
            bucket["sl_after_tp1"] += 1

    else:
        bucket[result] += 1


def finish_bucket(bucket):
    decided = (
        bucket["tp1"]
        + bucket["sl_before_tp1"]
    )

    bucket["decided"] = decided

    bucket["win_rate"] = (
        bucket["tp1"] / decided * 100
        if decided else None
    )

    bucket["tp1_rate_all"] = (
        bucket["tp1"] / bucket["total"] * 100
        if bucket["total"] else None
    )

    return bucket


def analyze_state(state):
    trades = state.get("tracked_signals", {})

    if not isinstance(trades, dict):
        trades = {}

    total = new_bucket()

    by_symbol = defaultdict(new_bucket)
    by_timeframe = defaultdict(new_bucket)
    by_pair = defaultdict(new_bucket)

    diagnostics = defaultdict(
        lambda: {
            "tp1": [],
            "sl_before_tp1": [],
        }
    )

    for trade in trades.values():

        if not isinstance(trade, dict):
            continue

        symbol = str(
            trade.get("symbol") or "UNKNOWN"
        )

        timeframe = str(
            trade.get("timeframe") or "UNKNOWN"
        )

        add_trade(total, trade)
        add_trade(by_symbol[symbol], trade)
        add_trade(by_timeframe[timeframe], trade)
        add_trade(
            by_pair[f"{symbol} / {timeframe}"],
            trade,
        )

        result = classify_trade(trade)

        if result not in ("tp1", "sl_before_tp1"):
            continue

        group = (
            "tp1"
            if result == "tp1"
            else "sl_before_tp1"
        )

        values = trade.get("diagnostics", {})

        if not isinstance(values, dict):
            continue

        for name, value in values.items():

            number = safe_float(value)

            if number is not None:
                diagnostics[name][group].append(number)

    return {
        "total": finish_bucket(total),

        "by_symbol": {
            key: finish_bucket(value)
            for key, value in sorted(by_symbol.items())
        },

        "by_timeframe": {
            key: finish_bucket(value)
            for key, value in sorted(by_timeframe.items())
        },

        "by_pair": {
            key: finish_bucket(value)
            for key, value in sorted(by_pair.items())
        },

        "diagnostics": dict(diagnostics),
    }


def read_python_constants(path):
    """
    Python AST orqali literal konfiguratsiyalarni o'qiydi.
    Bot kodi import qilinmaydi va ishga tushirilmaydi.
    """

    if not path.exists():
        return {}, [f"{path.name} topilmadi"]

    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except Exception as exc:
        return {}, [f"{path.name} AST xatosi: {exc}"]

    wanted = {
        "SYMBOL_GROUPS",
        "TIMEFRAMES",
        "MIN_SCORE",
        "ADX_MIN",
        "ATR_MULTIPLIER",
        "MIN_CANDLES",
        "CANDLE_LIMIT",
    }

    found = {}

    for node in tree.body:

        if not isinstance(node, ast.Assign):
            continue

        for target in node.targets:

            if not isinstance(target, ast.Name):
                continue

            if target.id not in wanted:
                continue

            try:
                found[target.id] = ast.literal_eval(node.value)
            except Exception:
                continue

    return found, []


def inspect_strategy():
    config, errors = read_python_constants(BOT_FILE)

    result = {
        "bot_name": BOT_NAME,
        "config": config,
        "errors": errors,
        "signal_timeframes": [],
        "entry_rules": [
            "EMA20 / EMA50 / EMA200 trend",
            "RSI confirmation",
            "ADX minimum",
            "+DI / -DI direction",
            "H1 trend confirmation",
            "H4 trend confirmation",
            "D1 direction bonus",
            "MACD confirmation",
            "Instrument-specific market filter",
        ],
        "sl_tp": {
            "sl": "ATR * instrument group multiplier",
            "tp1": "1.5R",
            "tp2": "2.0R",
            "tp3": "3.0R",
        },
    }

    if not BOT_FILE.exists():
        result["errors"].append("bot_v4.py topilmadi")
        return result

    source = BOT_FILE.read_text(encoding="utf-8")

    # Amaldagi asosiy signal siklini tekshirish.
    if 'for timeframe in ("M15",):' in source:
        result["signal_timeframes"] = ["M15"]
    else:
        result["signal_timeframes"] = [
            "Signal timeframe sikli avtomatik aniqlanmadi"
        ]
        result["errors"].append(
            "Signal timeframe sikli o'zgargan yoki aniqlanmadi"
        )

    if "h1_dir != expected or h4_dir != expected" not in source:
        result["errors"].append(
            "H1/H4 tasdiqlash qoidasi topilmadi"
        )

    if "ATR_MULTIPLIER" not in source:
        result["errors"].append(
            "ATR SL/TP konfiguratsiyasi topilmadi"
        )

    return result


def inspect_tracker():
    if not TRACKER_FILE.exists():
        return ["signal_tracker.py topilmadi"]

    source = TRACKER_FILE.read_text(
        encoding="utf-8"
    )

    warnings = []

    if 'item["status"] = "SL_HIT"' in source:
        warnings.append(
            "Tracker TP1 dan keyin ham keyingi SL tegsa "
            "statusni SL_HIT qilib belgilashi mumkin. "
            "Auditor bunday signalni TP1 muvaffaqiyati "
            "sifatida hisoblaydi."
        )

    if 'item["status"] = "AMBIGUOUS"' in source:
        warnings.append(
            "Bir shamda TP va SL tegsa tracker AMBIGUOUS "
            "deb belgilaydi. Bu to'g'ri ehtiyotkor yondashuv."
        )

    if 'if status in terminal_statuses:' in source:
        warnings.append(
            "Yakunlangan signallar qayta tekshirilmaydi. "
            "Tracker terminal statuslari saqlanib qoladi."
        )

    if not warnings:
        warnings.append(
            "Avtomatik tracker tekshiruvida aniq qoida topilmadi. "
            "Bu tracker to'liq xatosiz degani emas."
        )

    return warnings


def pct(value):
    if value is None:
        return "N/A"

    return f"{value:.2f}%"


def table_line(name, item):
    return (
        f"| {name} | {item['total']} | "
        f"{item['tp1']} | {item['tp2']} | "
        f"{item['tp3']} | "
        f"{item['sl_before_tp1']} | "
        f"{item['sl_after_tp1']} | "
        f"{item['open']} | "
        f"{item['ambiguous']} | "
        f"{pct(item['win_rate'])} |"
    )


def build_report(state_report, strategy, errors, tracker):
    now = datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# KELAJAK SARI — AI AUDITOR",
        "",
        f"Tekshiruv vaqti: {now}",
        "",
        "## 1. Umumiy natijalar",
        "",
    ]

    if errors:
        lines += [
            "### Ma'lumot xatolari",
            "",
        ]

        for error in errors:
            lines.append(f"- {error}")

        lines.append("")

    if state_report is None:
        lines += [
            "State ma'lumotlari mavjud emas.",
            "",
        ]
    else:
        total = state_report["total"]

        lines += [
            "| Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            (
                f"| {total['total']} | {total['tp1']} | "
                f"{total['tp2']} | {total['tp3']} | "
                f"{total['sl_before_tp1']} | "
                f"{total['sl_after_tp1']} | "
                f"{total['open']} | "
                f"{total['ambiguous']} | "
                f"{pct(total['win_rate'])} |"
            ),
            "",
            "Win rate = TP1 / (TP1 + TP1 gacha SL).",
            "",
            "TP1 ga yetgan signal keyin SL bo'lsa ham "
            "TP1 muvaffaqiyati sifatida hisoblanadi.",
            "",
            "## 2. Instrumentlar bo'yicha",
            "",
            "| Instrument | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in state_report["by_symbol"].items():
            lines.append(table_line(name, item))

        lines += [
            "",
            "## 3. Timeframe bo'yicha",
            "",
            "| Timeframe | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in state_report["by_timeframe"].items():
            lines.append(table_line(name, item))

        lines += [
            "",
            "## 4. Instrument + timeframe",
            "",
            "| Juftlik | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in state_report["by_pair"].items():
            lines.append(table_line(name, item))

        lines += [
            "",
            "## 5. Indikator diagnostikasi",
            "",
            "Quyidagi qiymatlar saqlangan signallarning diagnostika "
            "o'rtachalaridir. Ular mustaqil backtest yoki "
            "indikator samaradorligining isboti emas.",
            "",
            "| Indikator | TP1 o'rtacha | TP1 gacha SL o'rtacha | TP1 soni | SL soni |",
            "|---|---:|---:|---:|---:|",
        ]

        for name, groups in sorted(
            state_report["diagnostics"].items()
        ):
            wins = groups["tp1"]
            losses = groups["sl_before_tp1"]

            win_avg = (
                statistics.mean(wins)
                if wins else None
            )

            loss_avg = (
                statistics.mean(losses)
                if losses else None
            )

            win_text = (
                f"{win_avg:.5f}"
                if win_avg is not None else "N/A"
            )

            loss_text = (
                f"{loss_avg:.5f}"
                if loss_avg is not None else "N/A"
            )

            lines.append(
                f"| {name} | {win_text} | {loss_text} | "
                f"{len(wins)} | {len(losses)} |"
            )

        if not state_report["diagnostics"]:
            lines.append(
                "| Ma'lumot yo'q | N/A | N/A | 0 | 0 |"
            )

    lines += [
        "",
        "## 6. Kelajak sari strategiyasi",
        "",
        f"- Bot: {strategy['bot_name']}",
        f"- Signal timeframe: {', '.join(strategy['signal_timeframes'])}",
        "- Kirish qoidalari:",
    ]

    for rule in strategy["entry_rules"]:
        lines.append(f"  - {rule}")

    config = strategy.get("config", {})

    for key in (
        "SYMBOL_GROUPS",
        "TIMEFRAMES",
        "MIN_SCORE",
        "ADX_MIN",
        "ATR_MULTIPLIER",
        "MIN_CANDLES",
        "CANDLE_LIMIT",
    ):
        if key in config:
            lines.append(
                f"- {key}: `{json.dumps(config[key], ensure_ascii=False)}`"
            )

    lines += [
        "- Stop-loss: ATR asosida",
        "- TP1: 1.5R",
        "- TP2: 2.0R",
        "- TP3: 3.0R",
        "",
        "## 7. Tracker tekshiruvi",
        "",
    ]

    for warning in tracker:
        lines.append(f"- {warning}")

    lines += [
        "",
        "## 8. Muhim cheklovlar",
        "",
        "- Bu hisobot saqlangan signal natijalarini tahlil qiladi.",
        "- Brokerdagi haqiqiy ijro narxlari olinmaydi.",
        "- Spread, komissiya va slippage hisoblanmaydi.",
        "- Ochiq signallar win rate hisobiga kiritilmaydi.",
        "- Noaniq shamlar yutuq yoki zarar deb taxmin qilinmaydi.",
        "- Diagnostika indikatorlari mustaqil backtest emas.",
        "- Bu versiya tarixiy shamlar bilan strategiyani qayta sinamaydi.",
        "- Auditor botning jonli strategiyasini o'zgartirmaydi.",
        "",
    ]

    return "\n".join(lines)


def main():
    REPORT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    errors = []

    state, error = load_json(STATE_FILE)

    if error:
        errors.append(error)

    state_report = (
        analyze_state(state)
        if state is not None else None
    )

    strategy = inspect_strategy()
    tracker = inspect_tracker()

    errors.extend(strategy.get("errors", []))

    report = build_report(
        state_report,
        strategy,
        errors,
        tracker,
    )

    json_report = {
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "bot": BOT_NAME,
        "state": state_report,
        "strategy": strategy,
        "tracker_warnings": tracker,
        "errors": errors,

        "historical_backtest": {
            "implemented": False,
            "reason": (
                "Bu versiya faqat saqlangan signallarni "
                "tekshiradi. Tarixiy shamlar bilan "
                "strategiya backtesti keyingi bosqichda qo'shiladi."
            ),
        },
    }

    md_path = REPORT_DIR / "latest_report.md"
    json_path = REPORT_DIR / "latest_report.json"

    md_path.write_text(
        report + "\n",
        encoding="utf-8",
    )

    json_path.write_text(
        json.dumps(
            json_report,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(report)

    summary_path = os.environ.get(
        "GITHUB_STEP_SUMMARY"
    )

    if summary_path:
        with open(
            summary_path,
            "a",
            encoding="utf-8",
        ) as file:
            file.write(report + "\n")

    print("\nAUDIT SUCCESS")
    print(f"Markdown: {md_path}")
    print(f"JSON: {json_path}")


if __name__ == "__main__":
    main()
