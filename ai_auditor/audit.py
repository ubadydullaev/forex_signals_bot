
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
FREE FOREX AI AUDITOR — Phase 1
Read-only audit for V4 and V6 saved signal states.
No live bot files are modified.
"""

import json
import os
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "ai_auditor" / "reports"

V4_STATE = ROOT / "kelajak_sari_state.json"
V6_STATE = ROOT / "v6_signal_state.json"
V4_TRACKER = ROOT / "signal_tracker.py"


def load_json(path):
    if not path.exists():
        return None, f"Fayl topilmadi: {path.name}"

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            return None, f"Noto'g'ri JSON tuzilmasi: {path.name}"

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


def add_v4_trade(bucket, trade):
    bucket["total"] += 1

    hit = {
        int(x)
        for x in trade.get("hit_tps", [])
        if str(x).isdigit()
    }

    status = str(trade.get("status", "OPEN")).upper()

    if 1 in hit or status in ("TP1_HIT", "TP2_HIT", "TP3_HIT"):
        bucket["tp1"] += 1

        if 2 in hit or status in ("TP2_HIT", "TP3_HIT"):
            bucket["tp2"] += 1

        if 3 in hit or status == "TP3_HIT":
            bucket["tp3"] += 1

        if status == "SL_HIT":
            bucket["sl_after_tp1"] += 1

    elif status == "SL_HIT":
        bucket["sl_before_tp1"] += 1

    elif status == "AMBIGUOUS":
        bucket["ambiguous"] += 1

    elif status == "OPEN":
        bucket["open"] += 1

    else:
        bucket["other"] += 1


def finish_v4_bucket(bucket):
    decided = (
        bucket["tp1"]
        + bucket["sl_before_tp1"]
    )

    bucket["decided"] = decided
    bucket["win_rate"] = (
        bucket["tp1"] / decided * 100
        if decided else None
    )

    return bucket


def analyze_v4(state):
    trades = state.get("tracked_signals", {})

    if not isinstance(trades, dict):
        trades = {}

    total = new_bucket()
    by_symbol = defaultdict(new_bucket)
    by_timeframe = defaultdict(new_bucket)
    by_pair = defaultdict(new_bucket)

    indicator_values = defaultdict(
        lambda: {
            "tp1": [],
            "sl": [],
        }
    )

    for trade in trades.values():
        if not isinstance(trade, dict):
            continue

        symbol = str(trade.get("symbol") or "UNKNOWN")
        timeframe = str(trade.get("timeframe") or "UNKNOWN")

        add_v4_trade(total, trade)
        add_v4_trade(by_symbol[symbol], trade)
        add_v4_trade(by_timeframe[timeframe], trade)
        add_v4_trade(by_pair[f"{symbol} / {timeframe}"], trade)

        hit = {
            int(x)
            for x in trade.get("hit_tps", [])
            if str(x).isdigit()
        }
        status = str(trade.get("status", "OPEN")).upper()

        if 1 in hit or status in ("TP1_HIT", "TP2_HIT", "TP3_HIT"):
            result_group = "tp1"
        elif status == "SL_HIT":
            result_group = "sl"
        else:
            continue

        diagnostics = trade.get("diagnostics", {})
        if not isinstance(diagnostics, dict):
            continue

        for name, value in diagnostics.items():
            number = safe_float(value)
            if number is not None:
                indicator_values[name][result_group].append(number)

    return {
        "total": finish_v4_bucket(total),
        "by_symbol": {
            key: finish_v4_bucket(value)
            for key, value in sorted(by_symbol.items())
        },
        "by_timeframe": {
            key: finish_v4_bucket(value)
            for key, value in sorted(by_timeframe.items())
        },
        "by_pair": {
            key: finish_v4_bucket(value)
            for key, value in sorted(by_pair.items())
        },
        "indicators": dict(indicator_values),
    }


def new_v6_bucket():
    return {
        "total": 0,
        "tp": 0,
        "sl": 0,
        "ambiguous": 0,
        "open": 0,
        "other": 0,
    }


def add_v6_trade(bucket, trade):
    bucket["total"] += 1

    outcome = str(trade.get("outcome") or "").upper()
    status = str(trade.get("status") or "OPEN").upper()

    if outcome == "TP":
        bucket["tp"] += 1
    elif outcome == "SL":
        bucket["sl"] += 1
    elif outcome == "AMBIGUOUS":
        bucket["ambiguous"] += 1
    elif status != "CLOSED":
        bucket["open"] += 1
    else:
        bucket["other"] += 1


def finish_v6_bucket(bucket):
    decided = bucket["tp"] + bucket["sl"]
    bucket["decided"] = decided
    bucket["win_rate"] = (
        bucket["tp"] / decided * 100
        if decided else None
    )
    return bucket


def analyze_v6(state):
    trades = state.get("open_trades", {})

    if not isinstance(trades, dict):
        trades = {}

    total = new_v6_bucket()
    by_symbol = defaultdict(new_v6_bucket)
    by_timeframe = defaultdict(new_v6_bucket)

    for trade in trades.values():
        if not isinstance(trade, dict):
            continue

        symbol = str(trade.get("symbol") or "UNKNOWN")
        timeframe = str(trade.get("timeframe") or "UNKNOWN")

        add_v6_trade(total, trade)
        add_v6_trade(by_symbol[symbol], trade)
        add_v6_trade(by_timeframe[timeframe], trade)

    return {
        "total": finish_v6_bucket(total),
        "by_symbol": {
            key: finish_v6_bucket(value)
            for key, value in sorted(by_symbol.items())
        },
        "by_timeframe": {
            key: finish_v6_bucket(value)
            for key, value in sorted(by_timeframe.items())
        },
    }


def audit_tracker_code():
    if not V4_TRACKER.exists():
        return ["signal_tracker.py topilmadi; kod tekshiruvi o'tkazilmadi."]

    try:
        source = V4_TRACKER.read_text(encoding="utf-8")
    except Exception as exc:
        return [f"Tracker kodi o'qilmadi: {exc}"]

    warnings = []

    has_sl_branch = 'if sl_hit:' in source
    has_terminal_skip = '"TP1_HIT"' in source
    has_tp_history = 'item.get("hit_tps", [])' in source

    if has_sl_branch and has_terminal_skip and has_tp_history:
        warnings.append(
            "MUHIM: V4 tracker TP1 dan keyingi SL holatida "
            "signal statusini SL_HIT qilib belgilashi mumkin. "
            "Auditor bunday signalni TP1 muvaffaqiyati deb hisoblaydi, "
            "ammo Telegram xabari SL bo'lib qolishi mumkin."
        )

    if not warnings:
        warnings.append(
            "Avtomatik tekshiruvda aniq tracker ogohlantirishi topilmadi. "
            "Bu kod to'liq xatosiz degani emas."
        )

    return warnings


def pct(value):
    if value is None:
        return "N/A"
    return f"{value:.1f}%"


def v4_line(label, item):
    return (
        f"| {label} | {item['total']} | {item['tp1']} | "
        f"{item['tp2']} | {item['tp3']} | "
        f"{item['sl_before_tp1']} | {item['sl_after_tp1']} | "
        f"{item['open']} | {item['ambiguous']} | "
        f"{pct(item['win_rate'])} |"
    )


def v6_line(label, item):
    return (
        f"| {label} | {item['total']} | {item['tp']} | "
        f"{item['sl']} | {item['ambiguous']} | "
        f"{item['open']} | {pct(item['win_rate'])} |"
    )


def indicator_report(indicators):
    lines = [
        "### V4 indikator ko'rsatkichlari",
        "",
        "Quyidagi qiymatlar TP1 ga yetgan va TP1 ga yetmasdan SL bo'lgan "
        "signallarning saqlangan diagnostika qiymatlari o'rtachasidir. "
        "Bu sabab-oqibat yoki indikator samaradorligi isboti emas.",
        "",
        "| Indikator | TP1 o'rtacha | SL o'rtacha | TP1 soni | SL soni |",
        "|---|---:|---:|---:|---:|",
    ]

    for name, groups in sorted(indicators.items()):
        wins = groups["tp1"]
        losses = groups["sl"]

        win_avg = statistics.mean(wins) if wins else None
        loss_avg = statistics.mean(losses) if losses else None

        lines.append(
            f"| {name} | "
            f"{win_avg:.4f}" if win_avg is not None else f"| {name} | N/A"
        )

        if win_avg is not None:
            lines[-1] += " |"
        lines[-1] += (
            f" {loss_avg:.4f}" if loss_avg is not None else " N/A"
        )
        lines[-1] += f" | {len(wins)} | {len(losses)} |"

    if len(lines) == 6:
        lines.append("| Hozircha diagnostika ma'lumoti yo'q | - | - | 0 | 0 |")

    return lines


def build_report(v4, v6, errors):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "# FREE FOREX AI AUDITOR — HISOBOT",
        "",
        f"Tekshiruv vaqti: {now}",
        "",
        "> Bu auditor saqlangan signal natijalarini tahlil qiladi. "
        "Broker hisobidagi haqiqiy ijro, spread, komissiya va slippage "
        "bu hisobotda hisoblanmaydi.",
        "",
    ]

    if errors:
        lines += ["## Ma'lumot fayllari bo'yicha ogohlantirish", ""]
        lines += [f"- {error}" for error in errors]
        lines.append("")

    if v4 is not None:
        lines += [
            "## V4 — KELAJAK SARI",
            "",
            "| Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            (
                f"| {v4['total']['total']} | {v4['total']['tp1']} | "
                f"{v4['total']['tp2']} | {v4['total']['tp3']} | "
                f"{v4['total']['sl_before_tp1']} | "
                f"{v4['total']['sl_after_tp1']} | "
                f"{v4['total']['open']} | "
                f"{v4['total']['ambiguous']} | "
                f"{pct(v4['total']['win_rate'])} |"
            ),
            "",
            "TP1 ga yetgan signal keyin SL bo'lsa ham TP1 muvaffaqiyati "
            "sifatida hisoblanadi. Win rate faqat TP1 va TP1 gacha SL "
            "bo'lgan yakunlangan signallardan hisoblanadi.",
            "",
            "### V4 instrumentlar bo'yicha",
            "",
            "| Instrument | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in v4["by_symbol"].items():
            lines.append(v4_line(name, item))

        lines += [
            "",
            "### V4 timeframe bo'yicha",
            "",
            "| Timeframe | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in v4["by_timeframe"].items():
            lines.append(v4_line(name, item))

        lines += [
            "",
            "### V4 instrument + timeframe",
            "",
            "| Juftlik | Jami | TP1 | TP2 | TP3 | TP1 gacha SL | TP1 dan keyin SL | Ochiq | Noaniq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in v4["by_pair"].items():
            lines.append(v4_line(name, item))

        lines += [""] + indicator_report(v4["indicators"]) + [""]

    if v6 is not None:
        lines += [
            "## V6 — ASOSIY BOT",
            "",
            "| Jami | TP | SL | Noaniq | Ochiq | Win rate |",
            "|---:|---:|---:|---:|---:|---:|",
            (
                f"| {v6['total']['total']} | {v6['total']['tp']} | "
                f"{v6['total']['sl']} | {v6['total']['ambiguous']} | "
                f"{v6['total']['open']} | {pct(v6['total']['win_rate'])} |"
            ),
            "",
            "### V6 instrumentlar bo'yicha",
            "",
            "| Instrument | Jami | TP | SL | Noaniq | Ochiq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in v6["by_symbol"].items():
            lines.append(v6_line(name, item))

        lines += [
            "",
            "### V6 timeframe bo'yicha",
            "",
            "| Timeframe | Jami | TP | SL | Noaniq | Ochiq | Win rate |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]

        for name, item in v6["by_timeframe"].items():
            lines.append(v6_line(name, item))

        lines.append("")

    lines += [
        "## Kod auditi",
        "",
    ]

    for warning in audit_tracker_code():
        lines.append(f"- {warning}")

    lines += [
        "",
        "## Muhim cheklovlar",
        "",
        "- Ochiq signallar Win rate hisobiga kiritilmaydi.",
        "- V4 TP1 dan keyingi SL alohida ko'rsatiladi, lekin TP1 yutug'i hisoblanadi.",
        "- V6 hozirgi saqlangan formatida bitta TP natijasi mavjud; "
        "TP1/TP2/TP3 bosqichlari sifatida talqin qilinmaydi.",
        "- Indikator o'rtachalari mustaqil backtest emas.",
        "- Ushbu bosqich tarixiy shamlar bilan yangi indikator strategiyalarini "
        "qayta backtest qilmaydi.",
        "- Auditor V4/V6 kodlarini o'zgartirmaydi.",
    ]

    return "\n".join(lines) + "\n"


def main():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    errors = []

    v4_state, error = load_json(V4_STATE)
    if error:
        errors.append(error)

    v6_state, error = load_json(V6_STATE)
    if error:
        errors.append(error)

    v4_report = analyze_v4(v4_state) if v4_state else None
    v6_report = analyze_v6(v6_state) if v6_state else None

    report_text = build_report(v4_report, v6_report, errors)

    json_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "v4": v4_report,
        "v6": v6_report,
        "errors": errors,
        "tracker_warnings": audit_tracker_code(),
    }

    markdown_path = REPORT_DIR / "latest_report.md"
    json_path = REPORT_DIR / "latest_report.json"

    markdown_path.write_text(report_text, encoding="utf-8")
    json_path.write_text(
        json.dumps(json_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(report_text)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write(report_text)

    print(f"\nHisobot tayyor: {markdown_path}")
    print(f"JSON tayyor: {json_path}")


if __name__ == "__main__":
    main()
