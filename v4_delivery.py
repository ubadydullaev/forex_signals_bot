import logging
import time
import uuid
from datetime import datetime, timedelta

import bot_v4 as engine
import v4_state_store

BOT_LABEL = "🟣 KELAJAK SARI"
ADMIN_ID = str(engine.ADMIN_ID)

# Takroriy signal himoyasi
SIGNAL_COOLDOWN_MINUTES = 15

TERMINAL_STATUSES = {
    "SL_HIT",
    "AMBIGUOUS",
    "TP1_HIT",
    "TP2_HIT",
    "TP3_HIT",
}

_original_format_signal = engine.format_signal
_original_send_telegram = engine.send_telegram
_original_get_delivery_record = engine.get_delivery_record

_signal_messages = {}
MARKER_TTL_SECONDS = 600

v4_state_store.configure(engine)

engine.load_state = v4_state_store.load_state
engine.save_state = v4_state_store.save_state


def validate_signal(signal):
    required = (
        "symbol",
        "side",
        "timeframe",
        "entry",
        "sl",
        "tps",
        "score",
        "reward_risks",
    )

    for key in required:
        if key not in signal:
            raise ValueError(
                f"Signal maydonida xato: {key}"
            )

    if signal["side"] not in ("BUY", "SELL"):
        raise ValueError("Signal yo'nalishi noto'g'ri")

    if not signal["tps"]:
        raise ValueError("TP mavjud emas")

    if len(signal["tps"]) != len(signal["reward_risks"]):
        raise ValueError("TP va RR soni mos emas")

    return True


def parse_datetime(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            return None

        return result

    except (TypeError, ValueError):
        return None


def duplicate_signal_blocked(state, signal):
    symbol = str(signal["symbol"]).upper()
    timeframe = str(signal["timeframe"]).upper()

    tracked = state.get("tracked_signals", {})

    if not isinstance(tracked, dict):
        return False

    now = datetime.now().astimezone()
    latest_finished = None

    for item in tracked.values():
        if not isinstance(item, dict):
            continue

        old_symbol = str(
            item.get("symbol", "")
        ).upper()

        old_timeframe = str(
            item.get("timeframe", "")
        ).upper()

        if old_symbol != symbol:
            continue

        if old_timeframe != timeframe:
            continue

        status = str(
            item.get("status", "OPEN")
        ).upper()

        # Ochiq signal mavjud bo'lsa, yangi signal bloklanadi.
        if status == "OPEN":
            logging.info(
                "DUPLICATE BLOCK: %s %s — "
                "oldingi signal hali OPEN",
                symbol,
                timeframe,
            )
            return True

        if status not in TERMINAL_STATUSES:
            continue

        # Cooldown natija qayd etilgan vaqtdan boshlanadi.
        finished_time = parse_datetime(
            item.get("result_candle_time")
        )

        # Eski tracker yozuvlari uchun zaxira.
        if finished_time is None:
            finished_time = parse_datetime(
                item.get("created_at")
            )

        if (
            finished_time is not None
            and (
                latest_finished is None
                or finished_time > latest_finished
            )
        ):
            latest_finished = finished_time

    if latest_finished is not None:
        elapsed = now - latest_finished

        if elapsed < timedelta(
            minutes=SIGNAL_COOLDOWN_MINUTES
        ):
            remaining = (
                timedelta(minutes=SIGNAL_COOLDOWN_MINUTES)
                - elapsed
            ).total_seconds() / 60

            logging.info(
                "COOLDOWN BLOCK: %s %s — "
                "%.1f daqiqa kutish kerak",
                symbol,
                timeframe,
                remaining,
            )
            return True

    return False


def guarded_get_delivery_record(
    state,
    key,
    signature,
    users,
):
    # Avval mavjud sham/signature himoyasi.
    record = _original_get_delivery_record(
        state,
        key,
        signature,
        users,
    )

    if record is None:
        return None

    parts = key.split("_")

    if len(parts) < 2:
        logging.warning(
            "Delivery key noto'g'ri: %s",
            key,
        )
        return None

    symbol = parts[0]
    timeframe = parts[1]

    # Ochiq signal va cooldown himoyasi.
    if duplicate_signal_blocked(
        state,
        {
            "symbol": symbol,
            "timeframe": timeframe,
        },
    ):
        return None

    return record


def cleanup_markers():
    now = time.monotonic()

    expired = [
        marker
        for marker, item in _signal_messages.items()
        if now - item["created"] > MARKER_TTL_SECONDS
    ]

    for marker in expired:
        _signal_messages.pop(marker, None)


def format_public_signal(signal):
    validate_signal(signal)

    symbol = signal["symbol"]
    side = signal["side"]
    timeframe = signal["timeframe"]

    digits = engine.price_digits(symbol)

    def fmt(value):
        return f"{float(value):.{digits}f}"

    emoji = "🟢" if side == "BUY" else "🔴"

    lines = [
        BOT_LABEL,
        "",
        f"📊 <b>{signal['group']}</b>",
        f"{emoji} <b>{symbol} — {side}</b>",
        f"⏱ Timeframe: <b>{timeframe}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(signal['entry'])}</code>",
        f"🛑 SL: <code>{fmt(signal['sl'])}</code>",
        "",
        "<b>TAKE PROFIT</b>",
    ]

    for index, tp in enumerate(signal["tps"]):
        rr = float(signal["reward_risks"][index])

        lines.append(
            f"✅ TP{index + 1}: "
            f"<code>{fmt(tp)}</code> ({rr:.2f}R)"
        )

    lines.extend([
        "━━━━━━━━━━━━━━",
        f"📈 Signal score: <b>{signal['score']}/100</b>",
        "⚠️ Avval demo hisobda tekshiring.",
    ])

    return "\n".join(lines)


def format_signal_for_delivery(signal):
    cleanup_markers()
    validate_signal(signal)

    admin_message = (
        BOT_LABEL
        + "\n\n"
        + _original_format_signal(signal)
    )

    public_message = format_public_signal(signal)

    marker = "__KELAJAK_SARI_" + uuid.uuid4().hex + "__"

    _signal_messages[marker] = {
        "admin": admin_message,
        "public": public_message,
        "created": time.monotonic(),
    }

    return marker


def route_telegram_message(chat_id, message):
    recipient = str(chat_id)

    cleanup_markers()

    variants = _signal_messages.get(message)

    if variants:
        if recipient == ADMIN_ID:
            final_message = variants["admin"]
        else:
            final_message = variants["public"]
    else:
        final_message = BOT_LABEL + "\n\n" + str(message)

    return _original_send_telegram(
        recipient,
        final_message,
    )


# Himoya funksiyalarini asosiy botga ulash.
engine.get_delivery_record = guarded_get_delivery_record
engine.format_signal = format_signal_for_delivery
engine.send_telegram = route_telegram_message


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    logging.info("KELAJAK SARI DELIVERY ishga tushmoqda")
    logging.info("Takroriy signal himoyasi: ACTIVE")
    logging.info("Ochiq signal blokirovkasi: ACTIVE")
    logging.info(
        "Yakunlangan signaldan keyingi tanaffus: %s daqiqa",
        SIGNAL_COOLDOWN_MINUTES,
    )
    logging.info(
        "Cooldown hisoblash: result_candle_time"
    )
    logging.info("TP/SL tracker ulandi")
    logging.info("GitHub state saqlash tizimi ulandi")

    engine.main()
