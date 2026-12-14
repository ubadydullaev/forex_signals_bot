import logging
import time
import uuid

import bot_v4 as engine
import v4_state_store

BOT_LABEL = "🟣 KELAJAK SARI"

ADMIN_ID = str(engine.ADMIN_ID)

_original_format_signal = engine.format_signal
_original_send_telegram = engine.send_telegram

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


engine.format_signal = format_signal_for_delivery
engine.send_telegram = route_telegram_message


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    logging.info("KELAJAK SARI DELIVERY ishga tushmoqda")
    logging.info("TP/SL tracker ulandi")
    logging.info("GitHub state saqlash tizimi ulandi")

    engine.main()
