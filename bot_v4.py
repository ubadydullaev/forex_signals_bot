import os
import json
import time
import math
import logging
import subprocess
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
import pandas as pd
import numpy as np

from signal_tracker import (
    register_tracked_signal,
    evaluate_tracked_signals,
)

# =========================================================
# KELAJAK SARI — CONFIGURATION
# =========================================================

BOT_NAME = "KELAJAK SARI"

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ADMIN_ID = str(os.environ["TELEGRAM_CHAT_ID"])
WORKER_URL = os.environ["CLOUDFLARE_WORKER_URL"].rstrip("/")
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
REPOSITORY = os.environ["GITHUB_REPOSITORY"]
BRANCH = os.environ.get("GITHUB_REF_NAME", "main")

STATE_FILE = "kelajak_sari_state.json"

SYMBOL_GROUPS = {
    "CRYPTO": ["BTCUSD", "ETHUSD"],
    "FOREX": ["EURUSD", "GBPUSD", "AUDUSD", "USDCAD", "USDCHF"],
    "METALS": ["XAUUSD", "XAGUSD"],
    "INDEX": ["US500"],
}

SYMBOLS = [
    symbol
    for group in SYMBOL_GROUPS.values()
    for symbol in group
]

DUKASCOPY_SYMBOLS = {
    "EURUSD": "eurusd",
    "GBPUSD": "gbpusd",
    "AUDUSD": "audusd",
    "USDCAD": "usdcad",
    "USDCHF": "usdchf",
    "XAUUSD": "xauusd",
    "XAGUSD": "xagusd",
    "US500": "usa500idxusd",
}

BINANCE_SYMBOLS = {
    "BTCUSD": "BTCUSDT",
    "ETHUSD": "ETHUSDT",
}

TIMEFRAMES = {
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
    "H4": "4h",
}

TIMEFRAME_DATA = {
    "15m": ("m15", 7, 15 * 60 * 1000),
    "30m": ("m30", 10, 30 * 60 * 1000),
    "1h": ("h1", 20, 60 * 60 * 1000),
    "4h": ("h4", 75, 4 * 60 * 60 * 1000),
    "1d": ("d1", 500, 24 * 60 * 60 * 1000),
}

CANDLE_LIMIT = 1000
MIN_CANDLES = 220

MIN_SCORE = {
    "CRYPTO": 78,
    "FOREX": 78,
    "METALS": 78,
    "INDEX": 78,
}

ADX_MIN = {
    "CRYPTO": 20,
    "FOREX": 18,
    "METALS": 20,
    "INDEX": 20,
}

ATR_MULTIPLIER = {
    "CRYPTO": 1.8,
    "FOREX": 1.5,
    "METALS": 1.7,
    "INDEX": 1.6,
}

BINANCE_URL = "https://data-api.binance.vision/api/v3/klines"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

session = requests.Session()
session.headers.update({"User-Agent": "KelajakSari/2.0"})


# =========================================================
# COMMON HELPERS
# =========================================================

def group_of(symbol):
    for group, symbols in SYMBOL_GROUPS.items():
        if symbol in symbols:
            return group
    raise ValueError(f"Noma'lum instrument: {symbol}")


def price_digits(symbol):
    if symbol in ("BTCUSD", "ETHUSD", "XAUUSD"):
        return 2
    if symbol == "XAGUSD":
        return 3
    if symbol == "US500":
        return 1
    return 5


def candle_time(candle):
    return datetime.fromtimestamp(
        candle["timestamp"] / 1000,
        timezone.utc,
    )


def valid_number(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def valid_candle(candle):
    keys = ("open", "high", "low", "close")

    if not all(valid_number(candle.get(k)) for k in keys):
        return False

    if any(float(candle[k]) <= 0 for k in keys):
        return False

    if candle["high"] < candle["low"]:
        return False

    return (
        candle["low"] <= candle["open"] <= candle["high"]
        and candle["low"] <= candle["close"] <= candle["high"]
    )


# =========================================================
# MARKET DATA — BINANCE
# BTCUSD + ETHUSD
# =========================================================

def get_binance_candles(symbol, interval, limit=1000):
    market_symbol = BINANCE_SYMBOLS[symbol]

    response = session.get(
        BINANCE_URL,
        params={
            "symbol": market_symbol,
            "interval": interval,
            "limit": min(limit, 1000),
        },
        timeout=25,
    )
    response.raise_for_status()

    raw = response.json()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    candles = []

    for item in raw:
        try:
            timestamp = int(item[0])
            close_time = int(item[6])

            if close_time >= now_ms:
                continue

            candle = {
                "timestamp": timestamp,
                "time": datetime.fromtimestamp(
                    timestamp / 1000,
                    timezone.utc,
                ).isoformat(),
                "open": float(item[1]),
                "high": float(item[2]),
                "low": float(item[3]),
                "close": float(item[4]),
                "volume": float(item[5]),
            }

            if not valid_candle(candle):
                continue

            if not valid_number(candle["volume"]):
                continue

            candles.append(candle)

        except (IndexError, TypeError, ValueError):
            continue

    candles.sort(key=lambda x: x["timestamp"])

    if len(candles) < MIN_CANDLES:
        raise RuntimeError(
            f"{symbol}: Binance shamlar yetarli emas: "
            f"{len(candles)}/{MIN_CANDLES}"
        )

    return candles[-limit:]


# =========================================================
# MARKET DATA — DUKASCOPY
# FOREX + METALS + US500
# =========================================================

def get_dukascopy_candles(symbol, interval, limit=1000):
    dukascopy_symbol = DUKASCOPY_SYMBOLS.get(symbol)

    if not dukascopy_symbol:
        raise ValueError(f"Dukascopy kodi topilmadi: {symbol}")

    if interval not in TIMEFRAME_DATA:
        raise ValueError(f"Noto'g'ri timeframe: {interval}")

    tf, lookback_days, candle_ms = TIMEFRAME_DATA[interval]

    now = datetime.now(timezone.utc)

    from_date = (
        now - timedelta(days=lookback_days)
    ).strftime("%Y-%m-%d")

    to_date = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    output_dir = os.path.abspath("download")
    os.makedirs(output_dir, exist_ok=True)

    file_name = (
        f"{dukascopy_symbol}_{tf}_"
        f"{now.strftime('%Y%m%d%H%M%S')}"
    )

    output_file = os.path.join(
        output_dir,
        file_name + ".json",
    )

    command = [
        "npx",
        "--no-install",
        "dukascopy-node",
        "-i", dukascopy_symbol,
        "-from", from_date,
        "-to", to_date,
        "-t", tf,
        "-f", "json",
        "-v",
        "-dir", output_dir,
        "-fn", file_name,
        "--cache",
        "--retries", "3",
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=240,
    )

    if result.returncode != 0:
        details = (
            (result.stderr or "")
            + "\n"
            + (result.stdout or "")
        )[-2500:]

        raise RuntimeError(f"Dukascopy xatosi: {details}")

    if not os.path.exists(output_file):
        raise RuntimeError("Dukascopy JSON fayli topilmadi")

    with open(output_file, "r", encoding="utf-8") as file:
        raw = json.load(file)

    if not isinstance(raw, list):
        raise RuntimeError("Dukascopy JSON formati noto'g'ri")

    now_ms = int(now.timestamp() * 1000)
    by_time = {}

    for item in raw:
        try:
            timestamp = int(item["timestamp"])

            # Faqat yopilgan shamlar
            if timestamp + candle_ms > now_ms:
                continue

            candle = {
                "timestamp": timestamp,
                "time": datetime.fromtimestamp(
                    timestamp / 1000,
                    timezone.utc,
                ).isoformat(),
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": (
                    float(item["volume"])
                    if item.get("volume") is not None
                    else None
                ),
            }

            if not valid_candle(candle):
                continue

            if (
                candle["volume"] is not None
                and not valid_number(candle["volume"])
            ):
                candle["volume"] = None

            by_time[timestamp] = candle

        except (
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            continue

    candles = sorted(
        by_time.values(),
        key=lambda x: x["timestamp"],
    )

    if len(candles) < MIN_CANDLES:
        raise RuntimeError(
            f"{symbol} {interval}: shamlar yetarli emas: "
            f"{len(candles)}/{MIN_CANDLES}"
        )

    return candles[-limit:]


def get_candles(symbol, interval):
    if symbol in BINANCE_SYMBOLS:
        return get_binance_candles(symbol, interval)

    return get_dukascopy_candles(symbol, interval)


# =========================================================
# DATAFRAME
# =========================================================

def make_frame(candles):
    frame = pd.DataFrame(candles).copy()

    for column in (
        "open", "high", "low", "close", "volume", "timestamp"
    ):
        if column in frame:
            frame[column] = pd.to_numeric(
                frame[column],
                errors="coerce",
            )

    frame = frame.replace([np.inf, -np.inf], np.nan)

    frame = frame.dropna(
        subset=["open", "high", "low", "close", "timestamp"]
    )

    return frame.reset_index(drop=True)


# =========================================================
# INDICATORS
# =========================================================

def ema(series, period):
    return series.ewm(
        span=period,
        adjust=False,
        min_periods=period,
    ).mean()


def rsi(series, period=14):
    change = series.diff()

    gain = change.clip(lower=0)
    loss = -change.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))

    result = result.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100,
    )

    result = result.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0,
    )

    return result.fillna(50)


def atr(frame, period=14):
    previous_close = frame["close"].shift(1)

    tr = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - previous_close).abs(),
            (frame["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    return tr.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()


def adx(frame, period=14):
    """ADX with consistent Wilder smoothing for TR and directional movement."""
    up = frame["high"].diff()
    down = -frame["low"].diff()

    plus_dm = pd.Series(
        np.where((up > down) & (up > 0), up, 0.0),
        index=frame.index,
        dtype="float64",
    )
    minus_dm = pd.Series(
        np.where((down > up) & (down > 0), down, 0.0),
        index=frame.index,
        dtype="float64",
    )

    previous_close = frame["close"].shift(1)
    true_range = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - previous_close).abs(),
            (frame["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    smooth_tr = true_range.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean().replace(0, np.nan)

    smooth_plus = plus_dm.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    smooth_minus = minus_dm.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    plus_di = 100 * smooth_plus / smooth_tr
    minus_di = 100 * smooth_minus / smooth_tr
    denominator = (plus_di + minus_di).replace(0, np.nan)

    dx = 100 * (plus_di - minus_di).abs() / denominator
    adx_value = dx.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period,
    ).mean()

    return adx_value.fillna(0), plus_di.fillna(0), minus_di.fillna(0)


def anchored_vwap(m15_candles, symbol):
    """
    Anchored VWAP:
    CRYPTO: UTC kun boshlanganidan.
    METALS: London 08:00 dan.
    INDEX: New York 09:30 dan.

    M15 ma'lumotlari ishlatiladi.
    Hajm mavjud bo'lmasa VWAP qaytarilmaydi.
    """

    if not m15_candles:
        return None

    frame = make_frame(m15_candles)

    if len(frame) < 2 or "volume" not in frame:
        return None

    frame = frame.dropna(subset=["volume"]).copy()

    if len(frame) < 2:
        return None

    frame["volume"] = pd.to_numeric(
        frame["volume"],
        errors="coerce",
    )

    frame = frame.dropna(subset=["volume"])

    if len(frame) < 2:
        return None

    if (frame["volume"] < 0).any():
        return None

    frame["utc_time"] = pd.to_datetime(
        frame["timestamp"],
        unit="ms",
        utc=True,
    )

    latest_utc = frame["utc_time"].iloc[-1]

    if symbol in BINANCE_SYMBOLS:
        # Crypto: UTC 00:00 dan
        anchor_date = latest_utc.date()

        mask = (
            frame["utc_time"].dt.date == anchor_date
        )

    elif symbol in ("XAUUSD", "XAGUSD"):
        # Metals: London 08:00 dan
        london = frame["utc_time"].dt.tz_convert(
            "Europe/London"
        )

        latest_london = london.iloc[-1]

        if latest_london.hour < 8:
            return None

        anchor_date = latest_london.date()

        mask = (
            (london.dt.date == anchor_date)
            & (london.dt.hour >= 8)
        )

    elif symbol == "US500":
        # Index: New York 09:30 dan
        ny = frame["utc_time"].dt.tz_convert(
            "America/New_York"
        )

        latest_ny = ny.iloc[-1]

        if (
            latest_ny.hour < 9
            or (
                latest_ny.hour == 9
                and latest_ny.minute < 30
            )
        ):
            return None

        anchor_date = latest_ny.date()

        after_open = (
            (ny.dt.hour > 9)
            | (
                (ny.dt.hour == 9)
                & (ny.dt.minute >= 30)
            )
        )

        mask = (
            (ny.dt.date == anchor_date)
            & after_open
        )

    else:
        return None

    session_frame = frame.loc[mask].copy()

    if len(session_frame) < 2:
        return None

    volume = session_frame["volume"].astype(float)

    # Haqiqiy hajm yoki tick-volume nol bo'lsa VWAP yo'q.
    if volume.sum() <= 0:
        return None

    typical = (
        session_frame["high"]
        + session_frame["low"]
        + session_frame["close"]
    ) / 3

    result = (
        (typical * volume).sum()
        / volume.sum()
    )

    if not valid_number(result):
        return None

    return float(result)


def volume_confirmation(m15_candles, multiplier=1.05):
    """
    Oxirgi yopilgan M15 hajmi oldingi 20 sham
    o'rtacha hajmidan yuqori bo'lishi kerak.
    """

    if not m15_candles or len(m15_candles) < 21:
        return False

    frame = make_frame(m15_candles)

    if "volume" not in frame:
        return False

    volumes = frame["volume"].dropna()

    if len(volumes) < 21:
        return False

    previous = volumes.iloc[-21:-1]
    current = volumes.iloc[-1]

    average = previous.mean()

    if (
        not valid_number(average)
        or not valid_number(current)
        or average <= 0
    ):
        return False

    return float(current) >= float(average) * multiplier


def donchian(frame, period=20):
    previous = frame.iloc[:-1].tail(period)

    if len(previous) < period:
        return None, None

    return (
        float(previous["high"].max()),
        float(previous["low"].min()),
    )


def macd(frame):
    fast = ema(frame["close"], 12)
    slow = ema(frame["close"], 26)

    line = fast - slow
    signal = ema(line, 9)

    return (
        float(line.iloc[-1]),
        float(signal.iloc[-1]),
    )


def trend_direction(candles):
    if not candles or len(candles) < 220:
        return 0

    frame = make_frame(candles)
    close = frame["close"]

    e20 = ema(close, 20).iloc[-1]
    e50 = ema(close, 50).iloc[-1]
    e200 = ema(close, 200).iloc[-1]

    price = float(close.iloc[-1])

    if not all(
        valid_number(x)
        for x in (e20, e50, e200)
    ):
        return 0

    if e20 > e50 > e200 and price > e20:
        return 1

    if e20 < e50 < e200 and price < e20:
        return -1

    return 0


# =========================================================
# MARKET-SPECIFIC FILTERS
# =========================================================

def forex_session_active(timestamp):
    dt = datetime.fromtimestamp(
        timestamp / 1000,
        timezone.utc,
    )

    if dt.weekday() >= 5:
        return False

    london = dt.astimezone(
        ZoneInfo("Europe/London")
    )

    new_york = dt.astimezone(
        ZoneInfo("America/New_York")
    )

    london_active = 8 <= london.hour < 17
    new_york_active = 8 <= new_york.hour < 17

    return london_active or new_york_active


def forex_filter(frame, d1, timestamp, side):
    if not forex_session_active(timestamp):
        return False

    if not d1:
        return False

    previous_day = d1[-1]

    pivot = (
        float(previous_day["high"])
        + float(previous_day["low"])
        + float(previous_day["close"])
    ) / 3

    price = float(frame["close"].iloc[-1])

    if side == "BUY":
        return price > pivot

    return price < pivot


def crypto_filter(frame, m15, side):
    price = float(frame["close"].iloc[-1])
    average = anchored_vwap(m15, "BTCUSD")

    # Symbol aniq bo'lishi uchun analyze ichida
    # pastdagi parametrli tekshiruv ishlatiladi.
    if average is None:
        return False

    return (
        price > average
        if side == "BUY"
        else price < average
    )


def metals_filter(frame, m15, symbol, side):
    price = float(frame["close"].iloc[-1])

    average = anchored_vwap(m15, symbol)

    upper, lower = donchian(frame, 20)

    # VWAP mavjud bo'lmasa ham mustaqil Donchian breakout tekshiriladi.
    vwap_ok = False
    if average is not None:
        vwap_ok = (
            price > average
            if side == "BUY"
            else price < average
        )

    breakout_ok = False
    if upper is not None and lower is not None:
        breakout_ok = (
            price > upper
            if side == "BUY"
            else price < lower
        )

    return vwap_ok or breakout_ok


def index_filter(frame, m15, side):
    price = float(frame["close"].iloc[-1])

    average = anchored_vwap(m15, "US500")

    if average is None:
        return False

    vwap_ok = (
        price > average
        if side == "BUY"
        else price < average
    )

    if not m15:
        return False

    try:
        ny = ZoneInfo("America/New_York")

        latest_time = candle_time(
            m15[-1]
        ).astimezone(ny)

        # Opening Range faqat 10:00 dan keyin
        if (
            latest_time.hour < 10
        ):
            return False

        current_date = latest_time.date()

        opening = []

        for candle in m15:
            local = candle_time(candle).astimezone(ny)

            if (
                local.date() == current_date
                and (local.hour, local.minute) >= (9, 30)
                and (local.hour, local.minute) < (10, 0)
            ):
                opening.append(candle)

        # 09:30 va 09:45 M15 shamlarining ikkalasi kerak
        if len(opening) < 2:
            return False

        opening_high = max(
            x["high"] for x in opening
        )

        opening_low = min(
            x["low"] for x in opening
        )

        breakout = (
            price > opening_high
            if side == "BUY"
            else price < opening_low
        )

        return vwap_ok and breakout

    except Exception:
        logging.exception(
            "US500 Opening Range hisoblash xatosi"
        )
        return False


# =========================================================
# SYMBOL QUALITY FILTERS
# =========================================================

def symbol_quality_filter(symbol, side, entry, e20, rsi_value,
                          adx_value, plus_di, minus_di, atr_value, frame):
    """
    Qo'shimcha sifat filtri faqat oldingi kuzatuvlarda
    TP1 dan oldin SL ko'p qayd etilgan juftliklarga qo'llanadi.
    """
    settings = {
        "USDCHF": {
            "adx": 20, "di_gap": 3.0, "body": 0.35,
            "ema_atr": 0.90, "buy_rsi": (52, 65), "sell_rsi": (35, 48),
        },
        "USDCAD": {
            "adx": 20, "di_gap": 3.0, "body": 0.35,
            "ema_atr": 0.90, "buy_rsi": (52, 65), "sell_rsi": (35, 48),
        },
        "GBPUSD": {
            "adx": 19, "di_gap": 2.0, "body": 0.30,
            "ema_atr": 1.10, "buy_rsi": (52, 66), "sell_rsi": (34, 48),
        },
    }

    cfg = settings.get(symbol)
    if cfg is None:
        return True

    if adx_value < cfg["adx"]:
        return False

    di_gap = (
        plus_di - minus_di
        if side == "BUY"
        else minus_di - plus_di
    )
    if di_gap < cfg["di_gap"]:
        return False

    if abs(entry - e20) / atr_value > cfg["ema_atr"]:
        return False

    last = frame.iloc[-1]
    candle_range = float(last["high"] - last["low"])
    if candle_range <= 0:
        return False

    body_ratio = abs(float(last["close"] - last["open"])) / candle_range
    if body_ratio < cfg["body"]:
        return False

    low, high = cfg["buy_rsi"] if side == "BUY" else cfg["sell_rsi"]
    if not low <= rsi_value <= high:
        return False

    return True


# =========================================================
# SIGNAL ENGINE
# =========================================================

def analyze(
    symbol,
    timeframe,
    candles,
    h1,
    h4,
    d1,
    m15,
):
    group = group_of(symbol)

    if len(candles) < MIN_CANDLES:
        return None

    frame = make_frame(candles)

    if len(frame) < MIN_CANDLES:
        return None

    close = frame["close"]

    e20 = ema(close, 20).iloc[-1]
    e50 = ema(close, 50).iloc[-1]
    e200 = ema(close, 200).iloc[-1]

    rsi_value = float(rsi(close).iloc[-1])
    atr_value = float(atr(frame).iloc[-1])

    adx_series, plus_series, minus_series = adx(frame)

    adx_value = float(adx_series.iloc[-1])
    plus_di = float(plus_series.iloc[-1])
    minus_di = float(minus_series.iloc[-1])

    entry = float(close.iloc[-1])
    current = candles[-1]

    if not all(
        valid_number(x)
        for x in (
            e20,
            e50,
            e200,
            rsi_value,
            atr_value,
            adx_value,
            plus_di,
            minus_di,
        )
    ):
        return None

    if atr_value <= 0:
        return None

    # Local trend
    if e20 > e50 > e200 and entry > e20:
        side = "BUY"

    elif e20 < e50 < e200 and entry < e20:
        side = "SELL"

    else:
        return None

    # RSI confirmation
    if side == "BUY" and not 50 <= rsi_value <= 68:
        return None

    if side == "SELL" and not 32 <= rsi_value <= 50:
        return None

    # ADX + DI
    if adx_value < ADX_MIN[group]:
        return None

    if side == "BUY" and plus_di <= minus_di:
        return None

    if side == "SELL" and minus_di <= plus_di:
        return None

    # Selected-symbol quality gate; other instruments are unchanged.
    if not symbol_quality_filter(
        symbol, side, entry, float(e20), rsi_value,
        adx_value, plus_di, minus_di, atr_value, frame,
    ):
        return None

    # Higher timeframe confirmation
    h1_dir = trend_direction(h1)
    h4_dir = trend_direction(h4)
    d1_dir = trend_direction(d1)

    expected = 1 if side == "BUY" else -1

    if h1_dir != expected or h4_dir != expected:
        return None

    # Market-specific filters
    timestamp = int(current["timestamp"])

    market_confirmed = False
    volume_confirmed = False

    if group == "CRYPTO":
        average = anchored_vwap(m15, symbol)

        if average is None:
            return None

        vwap_ok = (
            entry > average
            if side == "BUY"
            else entry < average
        )

        volume_confirmed = volume_confirmation(
            m15,
            multiplier=1.05,
        )

        market_confirmed = (
            vwap_ok and volume_confirmed
        )

    elif group == "FOREX":
        market_confirmed = forex_filter(
            frame,
            d1,
            timestamp,
            side,
        )

    elif group == "METALS":
        market_confirmed = metals_filter(
            frame,
            m15,
            symbol,
            side,
        )

    elif group == "INDEX":
        volume_confirmed = volume_confirmation(
            m15,
            multiplier=1.05,
        )

        market_confirmed = (
            index_filter(frame, m15, side)
            and volume_confirmed
        )

    # Muhim: bozor filtri bajarilmasa signal yo'q
    if not market_confirmed:
        return None

    # Score
    score = 25

    if h1_dir == expected and h4_dir == expected:
        score += 20

    if d1_dir == expected:
        score += 5

    if adx_value >= 25:
        score += 15
    elif adx_value >= ADX_MIN[group]:
        score += 10

    if side == "BUY" and 52 <= rsi_value <= 65:
        score += 15
    elif side == "SELL" and 35 <= rsi_value <= 48:
        score += 15
    else:
        score += 10

    # MACD
    macd_line, macd_signal = macd(frame)

    if side == "BUY" and macd_line > macd_signal:
        score += 5

    elif side == "SELL" and macd_line < macd_signal:
        score += 5

    # Market confirmation
    score += 15

    if group in ("CRYPTO", "INDEX") and volume_confirmed:
        score += 5

    score = min(100, int(score))

    if score < MIN_SCORE[group]:
        return None

    # SL / TP
    multiplier = ATR_MULTIPLIER[group]
    risk = atr_value * multiplier

    if side == "BUY":
        sl = entry - risk

        tps = [
            entry + risk * 1.5,
            entry + risk * 2.0,
            entry + risk * 3.0,
        ]

    else:
        sl = entry + risk

        tps = [
            entry - risk * 1.5,
            entry - risk * 2.0,
            entry - risk * 3.0,
        ]

    reward_risks = [1.5, 2.0, 3.0]

    return {
        "symbol": symbol,
        "group": group,
        "timeframe": timeframe,
        "side": side,
        "score": score,
        "entry": entry,
        "sl": sl,
        "risk": risk,
        "tp1": tps[0],
        "tps": tps,
        "reward_risks": reward_risks,
        "risk_usd": None,
        "rewards_usd": [None, None, None],
        "candle_time": current["time"],
        "adx": adx_value,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "rsi": rsi_value,
        "atr": atr_value,
        "ema20": float(e20),
        "ema50": float(e50),
        "ema200": float(e200),
        "h1_direction": h1_dir,
        "h4_direction": h4_dir,
        "d1_direction": d1_dir,
    }


# =========================================================
# TELEGRAM
# =========================================================

def get_users():
    response = session.get(
        f"{WORKER_URL}/approved-users",
        headers={"X-Worker-Secret": WEBHOOK_SECRET},
        timeout=20,
    )

    response.raise_for_status()

    users = response.json().get("users", [])

    return sorted(
        set([ADMIN_ID] + [str(x) for x in users])
    )


def send_telegram(chat_id, message):
    response = session.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={
            "chat_id": str(chat_id),
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=25,
    )

    response.raise_for_status()

    result = response.json()

    if not result.get("ok"):
        raise RuntimeError(str(result))

    return True


def format_signal(signal):
    symbol = signal["symbol"]
    digits = price_digits(symbol)

    def fmt(value):
        return f"{float(value):.{digits}f}"

    emoji = "🟢" if signal["side"] == "BUY" else "🔴"

    lines = [
        "🟣 <b>KELAJAK SARI</b>",
        "",
        f"📊 Bozor: <b>{signal['group']}</b>",
        f"{emoji} <b>{symbol} — {signal['side']}</b>",
        f"⏱ Timeframe: <b>{signal['timeframe']}</b>",
        "━━━━━━━━━━━━━━",
        f"🎯 Entry: <code>{fmt(signal['entry'])}</code>",
        f"🛑 SL: <code>{fmt(signal['sl'])}</code>",
        "",
        "<b>TAKE PROFIT</b>",
    ]

    for i, tp in enumerate(signal["tps"]):
        rr = signal["reward_risks"][i]

        lines.append(
            f"✅ TP{i + 1}: <code>{fmt(tp)}</code> "
            f"({rr:.2f}R)"
        )

    lines.extend([
        "━━━━━━━━━━━━━━",
        f"📈 Signal score: <b>{signal['score']}/100</b>",
        f"ADX: {signal['adx']:.1f}",
        f"RSI: {signal['rsi']:.1f}",
        f"+DI: {signal['plus_di']:.1f}",
        f"-DI: {signal['minus_di']:.1f}",
        (
            f"EMA20: {fmt(signal['ema20'])} | "
            f"EMA50: {fmt(signal['ema50'])} | "
            f"EMA200: {fmt(signal['ema200'])}"
        ),
        "",
        "🕯 Faqat yopilgan sham asosida",
        "⚠️ Demo hisobda tekshiring. Avtomatik savdo emas.",
    ])

    return "\n".join(lines)


# =========================================================
# GITHUB STATE
# =========================================================

def state_url():
    return (
        f"https://api.github.com/repos/{REPOSITORY}"
        f"/contents/{STATE_FILE}"
    )


def github_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def load_state():
    response = session.get(
        state_url(),
        headers=github_headers(),
        params={"ref": BRANCH},
        timeout=25,
    )

    if response.status_code == 404:
        return {
            "signals": {},
            "tracked_signals": {},
        }, None

    response.raise_for_status()

    data = response.json()

    import base64

    raw = base64.b64decode(
        data["content"]
    ).decode("utf-8")

    state = json.loads(raw)

    state.setdefault("signals", {})
    state.setdefault("tracked_signals", {})

    return state, data.get("sha")


def save_state(state, sha):
    import base64

    raw = json.dumps(
        state,
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")

    payload = {
        "message": "Update KELAJAK SARI signal state",
        "content": base64.b64encode(raw).decode("utf-8"),
        "branch": BRANCH,
    }

    if sha:
        payload["sha"] = sha

    response = session.put(
        state_url(),
        headers=github_headers(),
        json=payload,
        timeout=30,
    )

    response.raise_for_status()

    return (
        response.json().get("content") or {}
    ).get("sha", sha)


def get_delivery_record(state, key, signature, users):
    old = state["signals"].get(key)

    if isinstance(old, str) and old == signature:
        return None

    if isinstance(old, dict) and old.get("signature") == signature:
        return {
            "signature": signature,
            "target_users": [
                str(x) for x in old.get("target_users", users)
            ],
            "delivered_to": [
                str(x) for x in old.get("delivered_to", [])
            ],
        }

    return {
        "signature": signature,
        "target_users": list(users),
        "delivered_to": [],
    }


# =========================================================
# MAIN
# =========================================================

def main():
    logging.info("KELAJAK SARI ishga tushdi")
    logging.info("Instrumentlar: %s", SYMBOLS)

    state, state_sha = load_state()
    users = get_users()

    if not users:
        raise RuntimeError(
            "Telegram foydalanuvchilari topilmadi"
        )

    cache = {}

    # Market data
    for symbol in SYMBOLS:
        for tf, interval in TIMEFRAMES.items():
            try:
                cache[(symbol, tf)] = get_candles(
                    symbol,
                    interval,
                )

                logging.info(
                    "%s %s: %s candles",
                    symbol,
                    tf,
                    len(cache[(symbol, tf)]),
                )

            except Exception as exc:
                logging.warning(
                    "%s %s data xatosi: %s",
                    symbol,
                    tf,
                    exc,
                )

        try:
            cache[(symbol, "D1")] = get_candles(
                symbol,
                "1d",
            )

        except Exception as exc:
            logging.warning(
                "%s D1 xatosi: %s",
                symbol,
                exc,
            )

    # TP/SL tracking
    tracking_changed = evaluate_tracked_signals(
        state,
        cache,
        send_telegram,
    )

    candidates = []

    for symbol in SYMBOLS:
        h1 = cache.get((symbol, "H1"), [])
        h4 = cache.get((symbol, "H4"), [])
        d1 = cache.get((symbol, "D1"), [])
        m15 = cache.get((symbol, "M15"), [])

        if not h1 or not h4 or not m15:
            continue

        for timeframe in ("M15",):
            candles = cache.get(
                (symbol, timeframe),
                [],
            )

            if not candles:
                continue

            try:
                signal = analyze(
                    symbol,
                    timeframe,
                    candles,
                    h1,
                    h4,
                    d1,
                    m15,
                )

                if signal is None:
                    continue

                key = f"{symbol}_{timeframe}"

                signature = (
                    f"{signal['candle_time']}_{signal['side']}"
                )

                record = get_delivery_record(
                    state,
                    key,
                    signature,
                    users,
                )

                if record is None:
                    continue

                pending = [
                    uid
                    for uid in record["target_users"]
                    if uid not in record["delivered_to"]
                ]

                if pending:
                    candidates.append(
                        (key, record, signal, pending)
                    )

            except Exception:
                logging.exception(
                    "%s %s signal tahlilida xato",
                    symbol,
                    timeframe,
                )

    candidates.sort(
        key=lambda item: item[2]["score"],
        reverse=True,
    )

    state_changed = tracking_changed
    sent = 0

    for key, record, signal, pending_users in candidates:
        message = format_signal(signal)
        delivered_now = 0

        for uid in pending_users:
            try:
                send_telegram(uid, message)

                if uid not in record["delivered_to"]:
                    record["delivered_to"].append(uid)

                delivered_now += 1

            except Exception:
                logging.exception(
                    "Telegram yuborilmadi: %s",
                    uid,
                )

            time.sleep(0.2)

        state["signals"][key] = record

        if register_tracked_signal(
            state,
            signal,
            record,
        ):
            state_changed = True

        state_changed = True

        if delivered_now:
            sent += 1

    if state_changed:
        state_sha = save_state(state, state_sha)

    logging.info(
        "KELAJAK SARI yakunlandi. Yangi signallar: %s",
        sent,
    )


if __name__ == "__main__":
    main()
