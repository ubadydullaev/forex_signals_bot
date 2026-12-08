
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import TIMEZONE, BROKER_TIMEZONE


M15_CANDLE_DURATION_MS = 15 * 60 * 1000


def _utc_offset_label(dt):
    offset = dt.utcoffset()

    if offset is None:
        return "UTC"

    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)

    hours = total_minutes // 60
    minutes = total_minutes % 60

    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def get_signal_timestamp_ms(candles_by_timeframe):
    candles_by_timeframe = candles_by_timeframe or {}

    candles = candles_by_timeframe.get("M15") or []

    if not candles:
        return None

    timestamp = getattr(candles[-1], "timestamp", None)

    if timestamp is None:
        return None

    try:
        timestamp = int(timestamp)
    except (TypeError, ValueError):
        return None

    # Modeldagi timestamp millisekundda.
    # Eski formatdagi sekund qiymati kelsa ham qo'llab-quvvatlaymiz.
    if timestamp < 1_000_000_000_000:
        timestamp *= 1000

    # Sham timestampi uning ochilish vaqtini bildiradi.
    # Signal yopilgan M15 sham asosida shakllanadi.
    return timestamp + M15_CANDLE_DURATION_MS


def format_signal_times(candles_by_timeframe):
    timestamp_ms = get_signal_timestamp_ms(
        candles_by_timeframe
    )

    if timestamp_ms is None:
        return (
            "🇺🇿 O‘zbekiston vaqti: aniqlanmadi\n"
            "🏦 Broker vaqti: aniqlanmadi"
        )

    utc_dt = datetime.fromtimestamp(
        timestamp_ms / 1000,
        tz=timezone.utc,
    )

    uzbek_dt = utc_dt.astimezone(
        ZoneInfo(TIMEZONE)
    )

    broker_dt = utc_dt.astimezone(
        ZoneInfo(BROKER_TIMEZONE)
    )

    uzbek_text = uzbek_dt.strftime("%d.%m.%Y %H:%M")
    broker_text = broker_dt.strftime("%d.%m.%Y %H:%M")

    return (
        f"🇺🇿 O‘zbekiston vaqti: "
        f"<b>{uzbek_text}</b> "
        f"({ _utc_offset_label(uzbek_dt) })\n"
        f"🏦 ForexClub MT5 vaqti: "
        f"<b>{broker_text}</b> "
        f"({broker_dt.tzname()}, "
        f"{_utc_offset_label(broker_dt)})"
    )


def get_signal_type_line(result):
    signal = result.signal
    timeframe = str(signal.timeframe).upper()

    if timeframe == "M15-CT":
        return (
            "⚠️ <b>COUNTER-TREND</b> "
            "🔻 <b>QARAMA-QARSHI</b>"
        )

    if timeframe == "M15-ST":
        overall = str(
            getattr(result, "trend", "UNKNOWN")
        ).upper()

        if "MTF:" in overall:
            overall = overall.split("MTF:", 1)[1].strip()

        signal_direction = (
            "BULLISH" if signal.side == "BUY" else "BEARISH"
        )

        if overall == signal_direction:
            return (
                "⚡ <b>QISQA MUDDATLI SIGNAL</b>\n"
                "Asosiy yo‘nalish bo‘yicha"
            )

        return (
            "⚡ <b>QISQA MUDDATLI SIGNAL</b>\n"
            "Asosiy trend noaniq"
        )

    if timeframe == "M15":
        return "📊 <b>ASOSIY YO‘NALISH SIGNALI</b>"

    return "📊 <b>ASOSIY SIGNAL</b>"
