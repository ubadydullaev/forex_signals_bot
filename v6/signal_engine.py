
from typing import Optional

from .config import TIMEFRAMES
from .models import Signal, AnalysisResult
from .indicators import calculate_indicators
from .market_structure import analyze_market_structure
from .mtf_analysis import analyze_mtf
from .validators import validate_market_data, validate_trade


# ==========================================
# V6 SETTINGS
# ==========================================

MINIMUM_CANDLES = 1000
MINIMUM_ALIGNMENT = 80.0
MINIMUM_MTF_COVERAGE = 75.0
MINIMUM_ADX = 15.0

SHORT_TERM_MINIMUM_ADX = 18.0
SHORT_TERM_COUNTER_ADX = 22.0

MINIMUM_RR = 1.5
STOP_ATR_MULTIPLIER = 1.5

RECENT_STRUCTURE_CANDLES = 12
RECENT_LIQUIDITY_CANDLES = 3

MACD_MOMENTUM_BARS = 4
MACD_MOMENTUM_CHANGE_THRESHOLD = 0.12
MINIMUM_ENTRY_CONFIRMATIONS = 3


# ==========================================
# ANALYSIS BATCH
# ==========================================

class AnalysisBatch:
    def __init__(self, results):
        self.results = tuple(results)
        if not self.results:
            raise ValueError("AnalysisBatch bo'sh bo'lishi mumkin")

    @property
    def signal(self):
        return self.results[0].signal

    @property
    def trend(self):
        return self.results[0].trend

    @property
    def strength(self):
        return self.results[0].strength

    @property
    def reasons(self):
        return self.results[0].reasons

    @property
    def symbol(self):
        return self.results[0].symbol

    @property
    def timeframe(self):
        return self.results[0].timeframe

    def __iter__(self):
        return iter(self.results)

    def __len__(self):
        return len(self.results)

    def __getitem__(self, index):
        return self.results[index]


# ==========================================
# COMMON HELPERS
# ==========================================

def _last_valid(values) -> Optional[float]:
    if not isinstance(values, (list, tuple)):
        return None

    for value in reversed(values):
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue

    return None


def _hold_result(
    symbol,
    reason,
    trend="UNKNOWN",
    strength=0.0,
    reasons=None,
):
    diagnostic_reasons = (
        tuple(reasons) if reasons is not None else (reason,)
    )
    complete_reason = "; ".join(diagnostic_reasons) or reason

    return AnalysisResult(
        symbol=symbol,
        timeframe="M15",
        signal=Signal(
            symbol=symbol,
            timeframe="M15",
            side="HOLD",
            reason=complete_reason,
        ),
        trend=trend,
        strength=strength,
        reasons=diagnostic_reasons,
    )


def _macd_values(macd_data):
    if not isinstance(macd_data, dict):
        return []

    arrays = (
        macd_data.get("macd"),
        macd_data.get("signal"),
        macd_data.get("histogram"),
    )

    if not all(isinstance(x, (list, tuple)) for x in arrays):
        return []

    length = min(len(x) for x in arrays)
    rows = []

    for index in range(length):
        try:
            values = tuple(float(x[index]) for x in arrays)
            if all(value == value for value in values):
                rows.append(values)
        except (TypeError, ValueError):
            continue

    return rows


# ==========================================
# MACD ANALYSIS
# ==========================================

def _analyze_macd_momentum(macd_data, direction):
    rows = _macd_values(macd_data)

    if not rows:
        return "UNKNOWN", "MACD ma'lumotlari mavjud emas"

    main, signal, histogram = rows[-1]

    if main > signal and histogram > 0:
        macd_direction = "BULLISH"
    elif main < signal and histogram < 0:
        macd_direction = "BEARISH"
    else:
        return "NEUTRAL", "MACD neutral"

    if macd_direction == direction:
        return "ALIGNED", "MACD yo'nalishni tasdiqladi"

    if len(rows) < MACD_MOMENTUM_BARS:
        return (
            "OPPOSING_UNCLEAR",
            "MACD qarama-qarshi, momentum uchun shamlar yetarli emas",
        )

    magnitudes = [
        abs(row[2])
        for row in rows[-MACD_MOMENTUM_BARS:]
    ]

    previous = (magnitudes[0] + magnitudes[1]) / 2
    recent = (magnitudes[2] + magnitudes[3]) / 2

    if previous <= 0:
        return "OPPOSING_UNCLEAR", "MACD momentum bazasi yetarli emas"

    weakening = (
        recent <= previous * (1 - MACD_MOMENTUM_CHANGE_THRESHOLD)
        and magnitudes[-1] < magnitudes[-2]
    )

    strengthening = (
        recent >= previous * (1 + MACD_MOMENTUM_CHANGE_THRESHOLD)
        and magnitudes[-1] > magnitudes[-2]
    )

    if weakening:
        change = (previous - recent) / previous * 100
        return (
            "OPPOSING_WEAKENING",
            f"Qarama-qarshi MACD momentum {change:.1f}% susaymoqda",
        )

    if strengthening:
        change = (recent - previous) / previous * 100
        return (
            "OPPOSING_STRENGTHENING",
            f"Qarama-qarshi MACD momentum {change:.1f}% kuchaymoqda",
        )

    return "OPPOSING_UNCLEAR", "MACD qarama-qarshi, momentum noaniq"


def _check_m30_momentum(direction, indicators):
    if not indicators:
        return False, ["M30 MACD tekshiruvi mavjud emas"]

    state, message = _analyze_macd_momentum(
        indicators.get("macd"),
        direction,
    )

    if state != "ALIGNED":
        return False, [f"M30 MACD blokladi: {message}"]

    return True, [f"M30: {message}"]


# ==========================================
# DIRECTIONAL INDICATOR
# ==========================================

def _di_direction(indicators):
    adx_data = indicators.get("adx", {})

    plus_di = _last_valid(adx_data.get("plus_di"))
    minus_di = _last_valid(adx_data.get("minus_di"))

    if plus_di is None or minus_di is None:
        return "UNKNOWN"

    if plus_di > minus_di:
        return "BULLISH"

    if minus_di > plus_di:
        return "BEARISH"

    return "UNKNOWN"


# ==========================================
# MAIN DIRECTION VALIDATION
# ==========================================

def _check_direction(
    direction,
    indicators,
    structure,
    candles,
    m30_indicators=None,
):
    if direction not in ("BULLISH", "BEARISH"):
        return False, ["Aniq yo'nalish topilmadi"]

    confirmations = []
    blockers = []
    observations = []

    expected = 1 if direction == "BULLISH" else -1

    st = _last_valid(
        indicators.get("supertrend", {}).get("direction")
    )

    if st == expected:
        confirmations.append("M15 Supertrend tasdiqladi")
    else:
        blockers.append("M15 Supertrend yo'nalishga qarshi")

    rsi = _last_valid(indicators.get("rsi_14"))

    if rsi is None:
        blockers.append("RSI ma'lumotlari mavjud emas")
    elif direction == "BULLISH" and 48 < rsi < 78:
        confirmations.append(f"RSI BUY: {rsi:.2f}")
    elif direction == "BEARISH" and 22 < rsi < 52:
        confirmations.append(f"RSI SELL: {rsi:.2f}")
    else:
        blockers.append(f"RSI mos emas: {rsi:.2f}")

    adx = _last_valid(indicators.get("adx", {}).get("adx"))

    if adx is None or adx < MINIMUM_ADX:
        blockers.append(f"ADX yetarli emas: {adx}")
    else:
        confirmations.append(f"ADX: {adx:.2f}")

    macd_state, macd_message = _analyze_macd_momentum(
        indicators.get("macd"),
        direction,
    )

    if macd_state in (
        "UNKNOWN",
        "OPPOSING_UNCLEAR",
        "OPPOSING_STRENGTHENING",
    ):
        blockers.append(f"MACD blokladi: {macd_message}")
    else:
        observations.append(macd_message)
        if macd_state in ("ALIGNED", "OPPOSING_WEAKENING"):
            confirmations.append(macd_message)

    structure_trend = structure.get("trend", "UNKNOWN")

    if structure_trend == direction:
        confirmations.append("Market structure tasdiqladi")
    else:
        recent_timestamps = {
            candle.timestamp
            for candle in candles[-RECENT_STRUCTURE_CANDLES:]
        }

        recent_events = [
            event for event in structure.get("events", [])
            if event.timestamp in recent_timestamps
            and event.direction == direction
        ]

        if recent_events:
            confirmations.append("Yaqinda BOS/CHOCH tasdiqlandi")
        else:
            blockers.append("Mos BOS/CHOCH topilmadi")

    if m30_indicators is not None:
        m30_ok, m30_reasons = _check_m30_momentum(
            direction,
            m30_indicators,
        )
        if not m30_ok:
            blockers.extend(m30_reasons)
        else:
            confirmations.extend(m30_reasons)

    recent_timestamps = {
        candle.timestamp
        for candle in candles[-RECENT_LIQUIDITY_CANDLES:]
    }

    matching_sweeps = [
        sweep for sweep in structure.get("liquidity_sweeps", [])
        if sweep.timestamp in recent_timestamps
        and sweep.direction == direction
    ]

    if matching_sweeps:
        confirmations.append("Liquidity sweep tasdiqlandi")

    if len(confirmations) < MINIMUM_ENTRY_CONFIRMATIONS:
        blockers.append(
            f"Tasdiqlar yetarli emas: "
            f"{len(confirmations)}/{MINIMUM_ENTRY_CONFIRMATIONS}"
        )

    reasons = blockers + confirmations + observations
    return len(blockers) == 0, reasons


# ==========================================
# MAIN TRADE BUILDER
# ==========================================

def _build_trade_result(
    symbol,
    direction,
    candles,
    m30_indicators,
    trend_label,
    strength,
    timeframe_label,
):
    indicators = calculate_indicators(candles)
    structure = analyze_market_structure(candles)

    confirmed, reasons = _check_direction(
        direction,
        indicators,
        structure,
        candles,
        m30_indicators=m30_indicators,
    )

    if not confirmed:
        return None, reasons

    entry = candles[-1].close
    atr = _last_valid(indicators.get("atr_14"))

    if atr is None or atr <= 0:
        return None, ["ATR mavjud emas yoki noto'g'ri"]

    side = "BUY" if direction == "BULLISH" else "SELL"
    distance = atr * STOP_ATR_MULTIPLIER

    if side == "BUY":
        stop_loss = entry - distance
        take_profit = entry + distance * MINIMUM_RR
    else:
        stop_loss = entry + distance
        take_profit = entry - distance * MINIMUM_RR

    validation = validate_trade(
        side=side,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        atr_value=atr,
        minimum_rr=MINIMUM_RR,
    )

    if not validation.valid:
        return None, validation.reasons

    adx = _last_valid(indicators.get("adx", {}).get("adx")) or 0.0

    # Bu texnik ball, foyda ehtimoli yoki kafolatlangan aniqlik emas.
    technical_score = min(
        85.0,
        strength * 0.7 + min(adx, 50.0) * 0.6,
    )

    signal = Signal(
        symbol=symbol,
        timeframe=timeframe_label,
        side=side,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        risk_reward=MINIMUM_RR,
        confidence=round(technical_score, 2),
        reason="; ".join(reasons),
    )

    return AnalysisResult(
        symbol=symbol,
        timeframe=timeframe_label,
        signal=signal,
        trend=trend_label,
        strength=round(strength, 2),
        reasons=tuple(reasons),
    ), reasons


# ==========================================
# EMA DIRECTION
# ==========================================

def _ema_direction(indicators):
    ema20 = _last_valid(indicators.get("ema_20"))
    ema50 = _last_valid(indicators.get("ema_50"))

    if ema20 is None or ema50 is None:
        return "UNKNOWN"

    if ema20 > ema50:
        return "BULLISH"
    if ema20 < ema50:
        return "BEARISH"

    return "UNKNOWN"


# ==========================================
# RECENT STRUCTURE HELPERS
# ==========================================

def _recent_structure_event(structure, candles, direction):
    recent_timestamps = {
        candle.timestamp
        for candle in candles[-RECENT_STRUCTURE_CANDLES:]
    }

    return [
        event for event in structure.get("events", [])
        if event.timestamp in recent_timestamps
        and event.direction == direction
    ]


def _recent_choch(structure, candles, direction):
    return [
        event for event in _recent_structure_event(
            structure,
            candles,
            direction,
        )
        if str(getattr(event, "event", "")).upper() == "CHOCH"
    ]


# ==========================================
# SHORT-TERM SIGNAL BUILDER
# ==========================================

def _build_short_term_result(
    symbol,
    direction,
    m15,
    m30,
    overall,
    alignment,
    coverage,
    higher_confirmation,
    lower_confirmation,
    countertrend=False,
):
    m15_indicators = calculate_indicators(m15)
    m30_indicators = calculate_indicators(m30)

    m15_adx = _last_valid(m15_indicators.get("adx", {}).get("adx"))
    m30_adx = _last_valid(m30_indicators.get("adx", {}).get("adx"))

    blockers = []
    confirmations = []
    observations = []

    # MTF must be sufficiently aligned and sufficiently covered.
    if alignment < MINIMUM_ALIGNMENT:
        blockers.append(
            f"ST/CT bloklandi: MTF alignment {alignment:.2f}% "
            f"(minimum {MINIMUM_ALIGNMENT:.0f}%)"
        )

    if coverage < MINIMUM_MTF_COVERAGE:
        blockers.append(
            f"ST/CT bloklandi: MTF coverage {coverage:.2f}% "
            f"(minimum {MINIMUM_MTF_COVERAGE:.0f}%)"
        )

    if not higher_confirmation:
        blockers.append("ST/CT bloklandi: D1/H4/H1 tasdig'i yetarli emas")

    if not lower_confirmation:
        blockers.append("ST/CT bloklandi: M30 katta trendni tasdiqlamadi")

    if m15_adx is None or m15_adx < SHORT_TERM_MINIMUM_ADX:
        blockers.append(f"M15 ADX past: {m15_adx}")

    if m30_adx is None or m30_adx < SHORT_TERM_MINIMUM_ADX:
        blockers.append(f"M30 ADX past: {m30_adx}")

    if countertrend and (
        m15_adx is None
        or m30_adx is None
        or m15_adx < SHORT_TERM_COUNTER_ADX
        or m30_adx < SHORT_TERM_COUNTER_ADX
    ):
        blockers.append(
            "CT bloklandi: M15 va M30 ADX kamida "
            f"{SHORT_TERM_COUNTER_ADX:.0f} bo'lishi kerak"
        )

    expected = 1 if direction == "BULLISH" else -1

    m15_st = _last_valid(
        m15_indicators.get("supertrend", {}).get("direction")
    )
    m30_st = _last_valid(
        m30_indicators.get("supertrend", {}).get("direction")
    )

    if m15_st == expected:
        confirmations.append("M15 Supertrend tasdiqladi")
    else:
        blockers.append("M15 Supertrend signal yo'nalishini tasdiqlamadi")

    if m30_st == expected:
        confirmations.append("M30 Supertrend tasdiqladi")
    else:
        blockers.append("M30 Supertrend signal yo'nalishini tasdiqlamadi")

    rsi = _last_valid(m15_indicators.get("rsi_14"))

    if rsi is None:
        blockers.append("M15 RSI mavjud emas")
    elif direction == "BULLISH" and 45 <= rsi <= 75:
        confirmations.append(f"M15 RSI BUY momentum: {rsi:.2f}")
    elif direction == "BEARISH" and 25 <= rsi <= 55:
        confirmations.append(f"M15 RSI SELL momentum: {rsi:.2f}")
    else:
        blockers.append(f"M15 RSI momentum mos emas: {rsi:.2f}")

    m15_macd_state, m15_macd_message = _analyze_macd_momentum(
        m15_indicators.get("macd"),
        direction,
    )

    if m15_macd_state == "ALIGNED":
        confirmations.append("M15 MACD yo'nalishni tasdiqladi")
    else:
        blockers.append(f"M15 MACD tasdiqlamadi: {m15_macd_message}")

    m30_macd_state, m30_macd_message = _analyze_macd_momentum(
        m30_indicators.get("macd"),
        direction,
    )

    if m30_macd_state == "ALIGNED":
        confirmations.append("M30 MACD yo'nalishni tasdiqladi")
    else:
        blockers.append(f"M30 MACD tasdiqlamadi: {m30_macd_message}")

    # ADX alone is not directional. DI must agree with the signal.
    m15_di = _di_direction(m15_indicators)
    m30_di = _di_direction(m30_indicators)

    if m15_di == direction:
        confirmations.append(f"M15 DI: {m15_di}")
    else:
        blockers.append(
            f"M15 DI yo'nalishi mos emas: {m15_di}"
        )

    if m30_di == direction:
        confirmations.append(f"M30 DI: {m30_di}")
    else:
        blockers.append(
            f"M30 DI yo'nalishi mos emas: {m30_di}"
        )

    structure = analyze_market_structure(m15)
    structure_trend = structure.get("trend", "UNKNOWN")

    structure_events = _recent_structure_event(
        structure,
        m15,
        direction,
    )

    if countertrend:
        choch_events = _recent_choch(
            structure,
            m15,
            direction,
        )

        if choch_events:
            confirmations.append("M15 yangi CHOCH tasdiqlandi")
        else:
            blockers.append(
                "CT bloklandi: signal yo'nalishida yangi CHOCH yo'q"
            )
    elif structure_trend == direction:
        confirmations.append("M15 market structure tasdiqladi")
    elif structure_events:
        confirmations.append("M15 yaqinda BOS/CHOCH tasdiqladi")
    else:
        blockers.append("M15 market structure tasdiqlamadi")

    if blockers:
        return None, blockers + confirmations + observations

    required_confirmations = 7 if countertrend else 6

    if len(confirmations) < required_confirmations:
        return None, [
            f"Tasdiqlar yetarli emas: "
            f"{len(confirmations)}/{required_confirmations}"
        ] + confirmations

    entry = m15[-1].close
    atr = _last_valid(m15_indicators.get("atr_14"))

    if atr is None or atr <= 0:
        return None, ["M15 ATR mavjud emas yoki noto'g'ri"]

    side = "BUY" if direction == "BULLISH" else "SELL"
    distance = atr * STOP_ATR_MULTIPLIER

    if side == "BUY":
        stop_loss = entry - distance
        take_profit = entry + distance * MINIMUM_RR
    else:
        stop_loss = entry + distance
        take_profit = entry - distance * MINIMUM_RR

    validation = validate_trade(
        side=side,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        atr_value=atr,
        minimum_rr=MINIMUM_RR,
    )

    if not validation.valid:
        return None, list(validation.reasons)

    # This is a technical score, not a statistically calibrated probability.
    technical_score = min(
        85.0,
        alignment * 0.30
        + min(m15_adx, 50.0) * 0.25
        + min(m30_adx, 50.0) * 0.25
        + len(confirmations) * 2.0,
    )

    signal_type = (
        "COUNTER-TREND SHORT-TERM"
        if countertrend
        else "SHORT-TERM SIGNAL"
    )

    timeframe_label = "M15-CT" if countertrend else "M15-ST"

    reasons = [
        signal_type,
        f"M15 ADX: {m15_adx:.2f}",
        f"M30 ADX: {m30_adx:.2f}",
        f"M15 DI: {m15_di}",
        f"M30 DI: {m30_di}",
        f"MTF: {overall}",
        f"MTF alignment: {alignment:.2f}%",
        f"MTF coverage: {coverage:.2f}%",
        f"Tasdiqlar: {len(confirmations)}/{required_confirmations}",
    ] + confirmations

    signal = Signal(
        symbol=symbol,
        timeframe=timeframe_label,
        side=side,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        risk_reward=MINIMUM_RR,
        confidence=round(technical_score, 2),
        reason="; ".join(reasons),
    )

    return AnalysisResult(
        symbol=symbol,
        timeframe=timeframe_label,
        signal=signal,
        trend=f"SHORT-TERM | MTF: {overall}",
        # IMPORTANT: real MTF alignment, not minimum ADX.
        strength=round(alignment, 2),
        reasons=tuple(reasons),
    ), reasons


# ==========================================
# SHORT-TERM ROUTER
# ==========================================

def _try_short_term_signal(
    symbol,
    m15,
    m30,
    mtf,
):
    overall = mtf.get("overall_trend", "UNKNOWN")
    alignment = float(mtf.get("alignment_percent", 0.0) or 0.0)
    coverage = float(mtf.get("coverage_percent", 0.0) or 0.0)

    higher_confirmation = bool(
        mtf.get("higher_confirmation", False)
    )
    lower_confirmation = bool(
        mtf.get("lower_confirmation", False)
    )

    m15_indicators = calculate_indicators(m15)
    m30_indicators = calculate_indicators(m30)

    m15_direction = _ema_direction(m15_indicators)
    m30_direction = _ema_direction(m30_indicators)

    if m15_direction not in ("BULLISH", "BEARISH"):
        return None, [
            f"M15 EMA yo'nalishi noaniq: {m15_direction}"
        ]

    if m30_direction not in ("BULLISH", "BEARISH"):
        return None, [
            f"M30 EMA yo'nalishi noaniq: {m30_direction}"
        ]

    countertrend = (
        overall in ("BULLISH", "BEARISH")
        and overall != m15_direction
    )

    # A normal short-term signal must not fight M30 EMA.
    if not countertrend and m15_direction != m30_direction:
        return None, [
            "ST bloklandi: M15 va M30 EMA yo'nalishlari qarama-qarshi"
        ]

    # A countertrend signal must be a genuine reversal attempt.
    if countertrend and m30_direction == m15_direction:
        observations = [
            "CT: M15 va M30 EMA yangi yo'nalishda moslashgan"
        ]
    elif countertrend:
        observations = [
            "CT: M30 EMA hali katta trend tomonida; CHOCH va DI shart"
        ]
    else:
        observations = []

    result, diagnostics = _build_short_term_result(
        symbol=symbol,
        direction=m15_direction,
        m15=m15,
        m30=m30,
        overall=overall,
        alignment=alignment,
        coverage=coverage,
        higher_confirmation=higher_confirmation,
        lower_confirmation=lower_confirmation,
        countertrend=countertrend,
    )

    return result, observations + diagnostics


# ==========================================
# COMPLETE SYMBOL ANALYSIS
# ==========================================

def analyze_symbol(symbol, candles_by_timeframe):
    # 1. Strict market-data validation
    for timeframe in TIMEFRAMES:
        candles = candles_by_timeframe.get(timeframe, [])

        validation = validate_market_data(
            candles,
            minimum_candles=MINIMUM_CANDLES,
        )

        if not validation.valid:
            reason = (
                f"{timeframe} data rejected: "
                + "; ".join(validation.reasons)
            )
            return AnalysisBatch([
                _hold_result(symbol, reason)
            ])

    # 2. Multi-timeframe analysis
    mtf = analyze_mtf(candles_by_timeframe)

    overall = mtf["overall_trend"]
    alignment = float(mtf["alignment_percent"])
    coverage = float(mtf.get("coverage_percent", 0.0))

    m15 = candles_by_timeframe["M15"]
    m30 = candles_by_timeframe["M30"]

    m30_indicators = calculate_indicators(m30)

    results = []
    main_signal_created = False

    # --------------------------------------
    # MAIN SIGNAL
    # --------------------------------------

    if overall in ("BULLISH", "BEARISH"):
        main_blockers = []

        if alignment < MINIMUM_ALIGNMENT:
            main_blockers.append(
                f"MTF alignment past: {alignment:.2f}%"
            )

        if not mtf.get("higher_confirmation", False):
            main_blockers.append(
                "D1, H4 and H1 tasdig'i yetarli emas"
            )

        if not mtf.get("lower_confirmation", False):
            main_blockers.append(
                "M30 katta timeframe yo'nalishini tasdiqlamadi"
            )

        if coverage < MINIMUM_MTF_COVERAGE:
            main_blockers.append(
                f"MTF coverage past: {coverage:.2f}%"
            )

        main_result, main_reasons = _build_trade_result(
            symbol=symbol,
            direction=overall,
            candles=m15,
            m30_indicators=m30_indicators,
            trend_label=overall,
            strength=alignment,
            timeframe_label="M15",
        )

        if main_blockers:
            combined = main_blockers + main_reasons
            results.append(
                _hold_result(
                    symbol,
                    "; ".join(combined),
                    overall,
                    alignment,
                    reasons=combined,
                )
            )

        elif main_result is not None:
            main_result.signal.reason = (
                "MAIN SIGNAL | " + main_result.signal.reason
            )
            results.append(main_result)
            main_signal_created = True

        else:
            results.append(
                _hold_result(
                    symbol,
                    "MAIN signal tasdiqlanmadi: "
                    + "; ".join(main_reasons),
                    overall,
                    alignment,
                    reasons=main_reasons,
                )
            )
    else:
        results.append(
            _hold_result(
                symbol,
                "Katta timeframe'larda aniq yo'nalish yo'q",
                overall,
                alignment,
            )
        )

    # --------------------------------------
    # SHORT-TERM SIGNAL
    # Strict MTF gate applies here too.
    # --------------------------------------

    short_result, short_diagnostics = _try_short_term_signal(
        symbol=symbol,
        m15=m15,
        m30=m30,
        mtf=mtf,
    )

    if short_result is not None:
        results.append(short_result)

    elif short_diagnostics and not main_signal_created:
        hold = results[0]
        combined = list(hold.reasons) + [
            "SHORT-TERM: " + item
            for item in short_diagnostics
        ]
        hold.reasons = tuple(combined)
        hold.signal.reason = "; ".join(combined)

    return AnalysisBatch(results)
