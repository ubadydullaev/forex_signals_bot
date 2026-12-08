import base64
import html
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import requests

from .config import SYMBOLS, TIMEFRAMES
from .data_pipeline import get_verified_market_data
from .signal_engine import analyze_symbol


VERSION = "V6"
CANDLE_LIMIT = 1000
MINIMUM_CANDLES = 1000
REQUEST_TIMEOUT = 25
MAX_STORED_SIGNALS = 1000
MAX_STORED_TRADES = 1000

TELEGRAM_ENABLED = (
    os.getenv("V6_ENABLE_TELEGRAM", "false").strip().lower() == "true"
)
TELEGRAM_SELF_TEST = (
    os.getenv("V6_TELEGRAM_SELF_TEST", "false").strip().lower() == "true"
)

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ADMIN_ID = os.getenv("TELEGRAM_CHAT_ID", "")
WORKER_URL = os.getenv("CLOUDFLARE_WORKER_URL", "").rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPOSITORY = os.getenv("GITHUB_REPOSITORY", "")
GITHUB_BRANCH = os.getenv("GITHUB_REF_NAME", "main")

STATE_FILE = "v6_signal_state.json"

session = requests.Session()
session.headers.update({"User-Agent": "ForexSignalsBot-V6/6.1"})

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("V6")


class StatePersistenceError(RuntimeError):
    pass


# ============================================================
# ENVIRONMENT
# ============================================================

def validate_environment():
    if not TELEGRAM_ENABLED:
        logger.info("Telegram dry-run rejimida.")
        return

    required = {
        "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
        "TELEGRAM_CHAT_ID": ADMIN_ID,
    }

    if not TELEGRAM_SELF_TEST:
        required.update({
            "CLOUDFLARE_WORKER_URL": WORKER_URL,
            "WEBHOOK_SECRET": WEBHOOK_SECRET,
            "GITHUB_TOKEN": GITHUB_TOKEN,
            "GITHUB_REPOSITORY": GITHUB_REPOSITORY,
        })

    missing = [name for name, value in required.items() if not value]

    if missing:
        raise RuntimeError(
            "Yetishmayotgan sozlamalar: " + ", ".join(missing)
        )


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram(chat_id, message):
    if not TELEGRAM_ENABLED:
        logger.info("Telegram o'chiq — yuborish bajarilmadi.")
        return False

    response = session.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={
            "chat_id": str(chat_id),
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()
    result = response.json()

    if not result.get("ok"):
        raise RuntimeError("Telegram API xatosi: " + str(result))

    return True


def run_telegram_self_test():
    message = (
        "✅ <b>FOREX SIGNALS V6 — TELEGRAM TEST</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Bot Telegram API bilan bog'landi.\n"
        "Bu test xabari, savdo signali emas."
    )

    if not send_telegram(ADMIN_ID, message):
        raise RuntimeError("Telegram test xabari yuborilmadi.")

    logger.info("[TELEGRAM SELF TEST OK]")

    return {
        "analyzed": 0,
        "buy": 0,
        "sell": 0,
        "hold": 0,
        "failed": 0,
        "delivery_failed": 0,
        "sent": 1,
        "duplicates": 0,
        "closed_tp": 0,
        "closed_sl": 0,
    }


def get_users():
    response = session.get(
        f"{WORKER_URL}/approved-users",
        headers={"X-Worker-Secret": WEBHOOK_SECRET},
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()
    payload = response.json()
    users = payload.get("users", [])

    if not isinstance(users, list):
        raise RuntimeError("Worker users ro'yxatini noto'g'ri qaytardi.")

    normalized = {
        str(user).strip()
        for user in users
        if user is not None and str(user).strip()
    }

    normalized.add(str(ADMIN_ID).strip())

    return sorted(normalized)


# ============================================================
# GITHUB STATE
# ============================================================

def state_url():
    return (
        "https://api.github.com/repos/"
        f"{GITHUB_REPOSITORY}/contents/{STATE_FILE}"
    )


def github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def validate_state(state):
    if not isinstance(state, dict):
        raise RuntimeError("V6 state formati noto'g'ri.")

    signals = state.setdefault("signals", {})
    open_trades = state.setdefault("open_trades", {})

    if not isinstance(signals, dict):
        raise RuntimeError("V6 signals formati noto'g'ri.")

    if not isinstance(open_trades, dict):
        raise RuntimeError("V6 open_trades formati noto'g'ri.")

    for key, record in signals.items():
        if not isinstance(key, str) or not isinstance(record, dict):
            raise RuntimeError("V6 state ichida noto'g'ri signal yozuvi.")

        if not isinstance(record.get("delivered_to", []), list):
            raise RuntimeError("delivered_to ro'yxati noto'g'ri.")

    for key, trade in open_trades.items():
        if not isinstance(key, str) or not isinstance(trade, dict):
            raise RuntimeError("V6 trade yozuvi noto'g'ri.")

        if not isinstance(trade.get("notified_to", []), list):
            raise RuntimeError("notified_to ro'yxati noto'g'ri.")

        if not isinstance(trade.get("watch_users", []), list):
            raise RuntimeError("watch_users ro'yxati noto'g'ri.")

    return state


def load_state():
    response = session.get(
        state_url(),
        headers=github_headers(),
        params={"ref": GITHUB_BRANCH},
        timeout=REQUEST_TIMEOUT,
    )

    if response.status_code == 404:
        return {
            "signals": {},
            "open_trades": {},
        }, None

    response.raise_for_status()
    data = response.json()

    try:
        raw = base64.b64decode(data["content"]).decode("utf-8")
        state = json.loads(raw)
    except (KeyError, ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError(
            "GitHub state faylini o'qib bo'lmadi."
        ) from exc

    return validate_state(state), data["sha"]


def save_state(state, sha):
    validate_state(state)

    raw = json.dumps(
        state,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")

    payload = {
        "message": "Update V6 signal and trade state",
        "content": base64.b64encode(raw).decode("utf-8"),
        "branch": GITHUB_BRANCH,
    }

    if sha:
        payload["sha"] = sha

    response = session.put(
        state_url(),
        headers=github_headers(),
        json=payload,
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    new_sha = (response.json().get("content") or {}).get("sha")

    if not new_sha:
        raise RuntimeError("GitHub yangi state SHA qaytarmadi.")

    return new_sha


# ============================================================
# SIGNAL STATE
# ============================================================

def make_signal_key(result, candles_by_timeframe):
    signal = result.signal
    candles = candles_by_timeframe.get("M15", [])

    if not candles:
        raise RuntimeError("M15 shamlar ro'yxati bo'sh.")

    timestamp = candles[-1].timestamp
    key = f"{signal.symbol}|{signal.timeframe}"
    signature = f"{timestamp}|{signal.side}"

    return key, signature


def get_delivery_record(state, key, signature, users):
    old = state["signals"].get(key)

    if isinstance(old, dict) and old.get("signature") == signature:
        delivered = {
            str(user).strip()
            for user in old.get("delivered_to", [])
            if str(user).strip()
        }

        return {
            "signature": signature,
            "target_users": list(users),
            "delivered_to": sorted(
                delivered.intersection(set(users))
            ),
        }

    return {
        "signature": signature,
        "target_users": list(users),
        "delivered_to": [],
    }


# ============================================================
# FORMATTING
# ============================================================

def format_price(symbol, value):
    if value is None:
        return "N/A"

    if symbol in ("EURUSD", "GBPUSD"):
        digits = 5
    elif symbol in ("XAUUSD", "XAGUSD"):
        digits = 3
    else:
        digits = 2

    return f"{value:.{digits}f}"


def get_signal_time_text(candles_by_timeframe=None):
    candles_by_timeframe = candles_by_timeframe or {}
    candles = candles_by_timeframe.get("M15") or []

    if not candles:
        return "Sham yopilgan vaqt: N/A (M15 sham topilmadi)"

    candle = candles[-1]

    if not getattr(candle, "is_closed", False):
        return "Sham yopilgan vaqt: N/A (M15 sham yopilmagan)"

    timestamp = getattr(candle, "timestamp", None)

    if timestamp is None:
        return "Sham yopilgan vaqt: N/A (timestamp mavjud emas)"

    try:
        # Candle.timestamp — UTC millisekunddagi sham ochilish vaqti.
        # M15 yopilish vaqti uchun 15 daqiqa qo'shiladi.
        close_utc = datetime.fromtimestamp(
            float(timestamp) / 1000.0,
            tz=timezone.utc,
        ) + timedelta(minutes=15)

        broker_time = close_utc.astimezone(
            timezone(timedelta(hours=1, minutes=45))
        )
        uzbekistan_time = close_utc.astimezone(
            timezone(timedelta(hours=5))
        )

        return (
            f"Sham yopilgan vaqt — Broker: "
            f"<b>{broker_time.strftime('%Y-%m-%d %H:%M')}</b> | "
            f"O'zbekiston: "
            f"<b>{uzbekistan_time.strftime('%Y-%m-%d %H:%M')}</b>"
        )

    except (OverflowError, OSError, TypeError, ValueError):
        return "Sham yopilgan vaqt: N/A (timestamp noto'g'ri)"


def get_strategy_label(timeframe):
    if timeframe == "M15-CT":
        return "⚠️ COUNTER-TREND 🔻 QARAMA-QARSHI"

    if timeframe == "M15-ST":
        return "⚡ QISQA MUDDATLI SIGNAL"

    return "🎯 ASOSIY STRATEGIYA"


def format_signal(result, candles_by_timeframe=None):
    signal = result.signal

    emoji = "🟢" if signal.side == "BUY" else "🔴"

    # Ba'zi eski test obyektlari va tashqi chaqiruvlarda timeframe
    # maydoni bo'lmasligi mumkin. Bunday holatda asosiy M15 deb olinadi.
    timeframe = getattr(signal, "timeframe", "M15")
    signal_type = get_strategy_label(timeframe)
    signal_time = get_signal_time_text(candles_by_timeframe)

    rr = (
        f"1:{signal.risk_reward:.2f}"
        if getattr(signal, "risk_reward", None) is not None
        else "N/A"
    )

    reason = html.escape(
        getattr(signal, "reason", "")
        or "Tasdiqlangan texnik shartlar"
    )

    confidence = getattr(signal, "confidence", 0.0) or 0.0
    strength = getattr(result, "strength", 0.0) or 0.0

    return (
        f"{emoji} <b>FOREX SIGNALS {VERSION}</b>\n"
        f"Signal turi: <b>{signal_type}</b>\n"
        f"{signal_time}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Instrument: <b>{html.escape(signal.symbol)}</b>\n"
        f"Yo'nalish: <b>{signal.side}</b>\n"
        f"Timeframe: <b>{html.escape(str(timeframe))}</b>\n"
        f"Entry: <code>{format_price(signal.symbol, signal.entry)}</code>\n"
        f"Stop Loss: <code>{format_price(signal.symbol, signal.stop_loss)}</code>\n"
        f"Take Profit: <code>{format_price(signal.symbol, signal.take_profit)}</code>\n"
        f"Risk/Reward: <b>{rr}</b>\n"
        f"Texnik baho: <b>{confidence:.2f}%</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"MTF yo'nalishi: <b>{html.escape(str(result.trend))}</b>\n"
        f"MTF mosligi: <b>{strength:.2f}%</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<b>Tasdiqlar:</b>\n{reason}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"<i>V6 avtomatik tahlili. Bu foyda kafolati emas.</i>"
    )


def get_public_entry_zone(result, candles_by_timeframe=None):
    signal = result.signal
    candles_by_timeframe = candles_by_timeframe or {}
    candles = candles_by_timeframe.get("M15") or []

    if candles:
        candle = candles[-1]
        candle_open = getattr(candle, "open", None)
        candle_close = getattr(candle, "close", None)

        if candle_open is not None and candle_close is not None:
            low = min(float(candle_open), float(candle_close))
            high = max(float(candle_open), float(candle_close))

            return (
                f"{format_price(signal.symbol, low)} – "
                f"{format_price(signal.symbol, high)}"
            )

    entry = format_price(signal.symbol, signal.entry)
    return f"{entry} – {entry}"


def format_public_signal(result, candles_by_timeframe=None):
    signal = result.signal
    emoji = "🟢" if signal.side == "BUY" else "🔴"

    entry_zone = get_public_entry_zone(
        result,
        candles_by_timeframe,
    )

    # timeframe bo'lmagan test/legacy obyektlar uchun xavfsiz default.
    timeframe = getattr(signal, "timeframe", "M15")
    strategy_label = get_strategy_label(timeframe)
    signal_time = get_signal_time_text(candles_by_timeframe)

    return (
        f"{emoji} <b>{html.escape(signal.symbol)} "
        f"{html.escape(signal.side)}</b>\n"
        f"Signal turi: <b>{strategy_label}</b>\n"
        f"{signal_time}\n"
        f"Kirish zonasi: <code>{entry_zone}</code>\n"
        f"SL: <code>{format_price(signal.symbol, signal.stop_loss)}</code>\n"
        f"TP: <code>{format_price(signal.symbol, signal.take_profit)}</code>"
    )


def format_signal_for_user(result, user_id, candles_by_timeframe=None):
    if str(user_id).strip() == str(ADMIN_ID).strip():
        return format_signal(result, candles_by_timeframe)

    return format_public_signal(
        result,
        candles_by_timeframe,
    )


# ============================================================
# MARKET DATA — 1000 CANDLES REQUIREMENT UNCHANGED
# ============================================================

def fetch_symbol_data(symbol):
    candles_by_timeframe = {}

    for timeframe in TIMEFRAMES:
        logger.info(
            "[DATA] %s %s yuklanmoqda",
            symbol,
            timeframe,
        )

        market = get_verified_market_data(
            symbol=symbol,
            timeframe=timeframe,
            limit=CANDLE_LIMIT,
        )

        candles = market.candles

        if len(candles) < MINIMUM_CANDLES:
            raise RuntimeError(
                f"{symbol} {timeframe}: shamlar yetarli emas "
                f"({len(candles)}/{MINIMUM_CANDLES})"
            )

        if not all(candle.is_closed for candle in candles):
            raise RuntimeError(
                f"{symbol} {timeframe}: yopilmagan sham aniqlandi."
            )

        candles_by_timeframe[timeframe] = candles

        logger.info(
            "[DATA OK] %s %s | candles=%s | source=%s",
            symbol,
            timeframe,
            len(candles),
            candles[-1].source,
        )

    return candles_by_timeframe


def analyze_one_symbol(symbol):
    candles = fetch_symbol_data(symbol)
    batch = analyze_symbol(symbol, candles)
    results = list(batch)

    for result in results:
        logger.info(
            "[V6 RESULT] %s | %s | %s | trend=%s | "
            "strength=%.2f%% | %s",
            symbol,
            result.signal.timeframe,
            result.signal.side,
            result.trend,
            result.strength,
            result.signal.reason,
        )

    return results, candles


def _normalize_results(value):
    if hasattr(value, "signal"):
        return [value]

    if isinstance(value, (list, tuple)):
        return list(value)

    try:
        return list(value)

    except TypeError as exc:
        raise RuntimeError(
            "Signal engine noto'g'ri natija qaytardi."
        ) from exc


# ============================================================
# OPEN TRADE REGISTRATION
# ============================================================

def register_open_trade(result, candles, users, state):
    signal = result.signal
    m15 = candles.get("M15", [])

    if not m15:
        raise RuntimeError(
            "Trade uchun M15 shamlar topilmadi."
        )

    key, signature = make_signal_key(result, candles)
    trade_id = f"{key}|{signature}"

    open_trades = state.setdefault("open_trades", {})

    if trade_id in open_trades:
        return trade_id

    entry_candle = m15[-1]

    open_trades[trade_id] = {
        "symbol": signal.symbol,
        "side": signal.side,
        "timeframe": signal.timeframe,
        "entry": float(signal.entry),
        "stop_loss": float(signal.stop_loss),
        "take_profit": float(signal.take_profit),
        "entry_timestamp": int(entry_candle.timestamp),
        "last_checked_timestamp": int(entry_candle.timestamp),
        "watch_users": sorted(
            set(str(user) for user in users)
        ),
        "notified_to": [],
        "outcome": None,
        "hit_timestamp": None,
        "status": "OPEN",
    }

    logger.info(
        "[TRADE REGISTERED] %s | %s",
        trade_id,
        signal.side,
    )

    return trade_id


# ============================================================
# TP / SL MONITOR
# ============================================================

def monitor_open_trades(symbol, candles, state, state_sha, stats):
    m15 = candles.get("M15", [])

    if not m15:
        return state_sha

    open_trades = state.setdefault("open_trades", {})

    for trade_id, trade in list(open_trades.items()):
        if trade.get("symbol") != symbol:
            continue

        if trade.get("status") == "CLOSED":
            continue

        # 1. Hali TP yoki SL aniqlanmagan trade'ni tekshiramiz.
        if not trade.get("outcome"):
            last_checked = int(
                trade.get("last_checked_timestamp", 0)
            )

            changed = False

            for candle in m15:
                timestamp = int(candle.timestamp)

                if timestamp <= last_checked:
                    continue

                low = float(candle.low)
                high = float(candle.high)

                side = trade["side"]
                sl = float(trade["stop_loss"])
                tp = float(trade["take_profit"])

                outcome = None

                # Bir shamda ikkalasiga tegsa, SL birinchi.
                if side == "BUY":
                    if low <= sl:
                        outcome = "SL"
                    elif high >= tp:
                        outcome = "TP"

                elif side == "SELL":
                    if high >= sl:
                        outcome = "SL"
                    elif low <= tp:
                        outcome = "TP"

                else:
                    logger.error(
                        "[INVALID TRADE SIDE] %s | %s",
                        trade_id,
                        side,
                    )
                    break

                trade["last_checked_timestamp"] = timestamp
                changed = True

                if outcome:
                    trade["outcome"] = outcome
                    trade["hit_timestamp"] = timestamp
                    trade["status"] = "CLOSING"

                    if outcome == "TP":
                        stats["closed_tp"] += 1
                    else:
                        stats["closed_sl"] += 1

                    logger.info(
                        "[TRADE HIT] %s | %s | timestamp=%s",
                        trade_id,
                        outcome,
                        timestamp,
                    )

                    break

            if changed:
                try:
                    state_sha = save_state(state, state_sha)

                except Exception as exc:
                    raise StatePersistenceError(
                        "Trade kuzatuv holatini saqlab bo'lmadi."
                    ) from exc

        # 2. TP yoki SL aniqlangan bo'lsa, xabar yuboramiz.
        outcome = trade.get("outcome")

        if not outcome:
            continue

        notified = set(
            str(user)
            for user in trade.get("notified_to", [])
        )

        users = [
            str(user)
            for user in trade.get("watch_users", [])
        ]

        symbol_name = html.escape(trade["symbol"])
        side = html.escape(trade["side"])

        if outcome == "TP":
            result_text = "🟢 TAKE PROFIT"
            hit_price = trade["take_profit"]

        else:
            result_text = "🔴 STOP LOSS"
            hit_price = trade["stop_loss"]

        message = (
            f"🏁 <b>FOREX SIGNALS V6 — NATIJA</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"Instrument: <b>{symbol_name}</b>\n"
            f"Yo'nalish: <b>{side}</b>\n"
            f"Timeframe: <b>{html.escape(trade['timeframe'])}</b>\n"
            f"Natija: <b>{result_text}</b>\n"
            f"Entry: <code>{format_price(trade['symbol'], trade['entry'])}</code>\n"
            f"Yakuniy narx: <code>{format_price(trade['symbol'], hit_price)}</code>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"<i>V6 M15 shamlar asosida kuzatdi. "
            f"Bu broker ijrosi haqida tasdiq emas.</i>"
        )

        for user in users:
            if user in notified:
                continue

            try:
                if not send_telegram(user, message):
                    raise RuntimeError(
                        "Telegram yuborishni tasdiqlamadi."
                    )

            except Exception:
                stats["delivery_failed"] += 1

                logger.exception(
                    "[TRADE RESULT DELIVERY ERROR] %s -> %s",
                    trade_id,
                    user,
                )

                continue

            notified.add(user)
            trade["notified_to"] = sorted(notified)

            try:
                state_sha = save_state(state, state_sha)

            except Exception as exc:
                raise StatePersistenceError(
                    "TP/SL xabari yuborildi, lekin state saqlanmadi."
                ) from exc

            logger.info(
                "[TRADE RESULT SENT] %s | %s -> %s",
                trade_id,
                outcome,
                user,
            )

        # 3. Barcha foydalanuvchilarga yetkazilgach yopamiz.
        if set(users).issubset(notified):
            if trade.get("status") != "CLOSED":
                trade["status"] = "CLOSED"

                try:
                    state_sha = save_state(state, state_sha)

                except Exception as exc:
                    raise StatePersistenceError(
                        "Yopilgan trade holatini saqlab bo'lmadi."
                    ) from exc

                logger.info(
                    "[TRADE CLOSED] %s | %s",
                    trade_id,
                    outcome,
                )

    return state_sha


# ============================================================
# SIGNAL DELIVERY
# ============================================================

def deliver_one_signal(result, candles, state, state_sha, users, stats):
    signal = result.signal

    if signal.side == "HOLD":
        stats["hold"] += 1

        logger.info(
            "[HOLD] %s | %s",
            signal.symbol,
            signal.reason,
        )

        return state_sha

    if signal.side == "BUY":
        stats["buy"] += 1

    elif signal.side == "SELL":
        stats["sell"] += 1

    else:
        raise RuntimeError(
            f"Noma'lum signal: {signal.side}"
        )

    key, signature = make_signal_key(result, candles)
    old = state["signals"].get(key)

    is_new_signal = not (
        isinstance(old, dict)
        and old.get("signature") == signature
    )

    record = get_delivery_record(
        state,
        key,
        signature,
        users,
    )

    if not TELEGRAM_ENABLED:
        logger.info(
            "[DRY RUN]\n%s",
            format_signal(result, candles),
        )
        return state_sha

    # Yangi signalni Telegram'dan oldin state'ga yozamiz.
    if is_new_signal:
        register_open_trade(
            result,
            candles,
            users,
            state,
        )

        state["signals"][key] = record

        try:
            state_sha = save_state(state, state_sha)

        except Exception as exc:
            raise StatePersistenceError(
                "Yangi signal va trade holatini saqlab bo'lmadi."
            ) from exc

    pending = [
        user
        for user in record["target_users"]
        if user not in record["delivered_to"]
    ]

    if not pending:
        stats["duplicates"] += 1

        logger.info(
            "[DUPLICATE] %s %s %s",
            signal.symbol,
            signal.timeframe,
            signal.side,
        )

        return state_sha

    for user in pending:
        try:
            message = format_signal_for_user(
                result,
                user,
                candles,
            )

            if not send_telegram(user, message):
                raise RuntimeError(
                    "Telegram yuborishni tasdiqlamadi."
                )

        except Exception:
            stats["delivery_failed"] += 1

            logger.exception(
                "[TELEGRAM ERROR] %s %s -> %s",
                signal.symbol,
                signal.timeframe,
                user,
            )

            continue

        record["delivered_to"].append(user)
        record["delivered_to"] = sorted(
            set(record["delivered_to"])
        )

        state["signals"][key] = record

        try:
            state_sha = save_state(state, state_sha)

        except Exception as exc:
            logger.exception("[STATE SAVE ERROR]")

            raise StatePersistenceError(
                "Signal yuborildi, lekin state saqlanmadi. "
                "Takroriy yuborish xavfi sabab runner to'xtatildi."
            ) from exc

        stats["sent"] += 1

        logger.info(
            "[SENT] %s %s %s -> %s",
            signal.symbol,
            signal.timeframe,
            signal.side,
            user,
        )

    return state_sha


# ============================================================
# MAIN
# ============================================================

def main():
    validate_environment()

    if TELEGRAM_SELF_TEST:
        return run_telegram_self_test()

    logger.info("=" * 60)
    logger.info("V6 TWO-DIRECTION SIGNAL ENGINE ISHGA TUSHDI")
    logger.info("Instrumentlar: %s", SYMBOLS)
    logger.info("Timeframes: %s", TIMEFRAMES)
    logger.info("Shamlar soni: %s", CANDLE_LIMIT)
    logger.info("Minimal shamlar: %s", MINIMUM_CANDLES)
    logger.info("Telegram: %s", TELEGRAM_ENABLED)
    logger.info("=" * 60)

    if TELEGRAM_ENABLED:
        state, state_sha = load_state()
        users = get_users()

        if not users:
            raise RuntimeError(
                "Tasdiqlangan foydalanuvchilar topilmadi."
            )

    else:
        state = {
            "signals": {},
            "open_trades": {},
        }
        state_sha = None
        users = []

    stats = {
        "analyzed": 0,
        "buy": 0,
        "sell": 0,
        "hold": 0,
        "failed": 0,
        "delivery_failed": 0,
        "sent": 0,
        "duplicates": 0,
        "closed_tp": 0,
        "closed_sl": 0,
    }

    for symbol in SYMBOLS:
        logger.info("[SYMBOL START] %s", symbol)

        try:
            raw_results, candles = analyze_one_symbol(symbol)

            # Oldin ochilgan trade'larni tekshiramiz.
            if TELEGRAM_ENABLED:
                state_sha = monitor_open_trades(
                    symbol,
                    candles,
                    state,
                    state_sha,
                    stats,
                )

            results = _normalize_results(raw_results)
            stats["analyzed"] += 1

            for result in results:
                state_sha = deliver_one_signal(
                    result,
                    candles,
                    state,
                    state_sha,
                    users,
                    stats,
                )

        except StatePersistenceError:
            raise

        except Exception:
            stats["failed"] += 1
            logger.exception(
                "[SYMBOL ERROR] %s",
                symbol,
            )

    # Signal tarixini cheklaymiz.
    if len(state["signals"]) > MAX_STORED_SIGNALS:
        state["signals"] = dict(
            list(state["signals"].items())[
                -MAX_STORED_SIGNALS:
            ]
        )

        if TELEGRAM_ENABLED:
            state_sha = save_state(state, state_sha)

    # Faqat yopilgan eski trade'larni tozalaymiz.
    open_trades = state.setdefault("open_trades", {})

    if len(open_trades) > MAX_STORED_TRADES:
        closed_items = [
            (key, value)
            for key, value in open_trades.items()
            if value.get("status") == "CLOSED"
        ]

        excess = len(open_trades) - MAX_STORED_TRADES

        for key, _ in closed_items[:excess]:
            open_trades.pop(key, None)

        if TELEGRAM_ENABLED:
            state_sha = save_state(state, state_sha)

    logger.info("=" * 60)
    logger.info("V6 YAKUNIY NATIJA: %s", stats)
    logger.info("=" * 60)

    return stats


if __name__ == "__main__":
    final_stats = main()

    if final_stats["failed"] or final_stats["delivery_failed"]:
        logger.error("V6 xatoliklar bilan yakunlandi.")
        sys.exit(1)
