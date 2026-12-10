
"""V6 Indicator Research Registry — 50 candidate indicators."""

INDICATORS = [
    ("EMA_20", "Trend"),
    ("EMA_50", "Trend"),
    ("EMA_200", "Trend"),
    ("SMA_20", "Trend"),
    ("SMA_50", "Trend"),
    ("SMA_150", "Trend"),
    ("WMA_20", "Trend"),
    ("HMA_20", "Trend"),
    ("VWMA_20", "Trend"),
    ("MACD", "Momentum"),
    ("RSI_14", "Momentum"),
    ("STOCHASTIC", "Momentum"),
    ("CCI_20", "Momentum"),
    ("WILLIAMS_R", "Momentum"),
    ("ROC_12", "Momentum"),
    ("MOMENTUM_10", "Momentum"),
    ("TRIX_15", "Momentum"),
    ("TSI", "Momentum"),
    ("PPO", "Momentum"),
    ("ADX_DI", "Trend"),
    ("SUPERTREND", "Trend"),
    ("BOLLINGER", "Volatility"),
    ("ATR_BREAKOUT", "Volatility"),
    ("KELTNER", "Volatility"),
    ("DONCHIAN", "Breakout"),
    ("STDDEV_BREAKOUT", "Volatility"),
    ("CHOPPINESS", "Trend"),
    ("HISTORICAL_VOLATILITY", "Volatility"),
    ("ULCER_INDEX", "Risk"),
    ("SESSION_VWAP", "Volume"),
    ("OBV", "Volume"),
    ("MFI", "Volume"),
    ("CMF", "Volume"),
    ("ACCUMULATION_DISTRIBUTION", "Volume"),
    ("FORCE_INDEX", "Volume"),
    ("DONCHIAN_BREAKOUT_20", "Breakout"),
    ("TURTLE_BREAKOUT_55", "Breakout"),
    ("PIVOT_POINTS", "SupportResistance"),
    ("FIBONACCI_50", "SupportResistance"),
    ("FRACTAL_BREAKOUT", "Breakout"),
    ("HEIKIN_ASHI", "Trend"),
    ("MARKET_STRUCTURE_BOS", "Structure"),
    ("MARKET_STRUCTURE_CHOCH", "Structure"),
    ("FAIR_VALUE_GAP", "Structure"),
    ("LIQUIDITY_SWEEP", "Structure"),
    ("ORDER_BLOCK", "Structure"),
    ("SUPPORT_RESISTANCE", "Structure"),
    ("ANCHORED_VWAP_50", "Volume"),
    ("VWAP_DEVIATION", "Volume"),
    ("EMA_CROSS_20_50", "Trend"),
]

INDICATOR_COUNT = len(INDICATORS)

if INDICATOR_COUNT != 50:
    raise RuntimeError(
        f"Expected 50 indicators, got {INDICATOR_COUNT}"
    )

INDICATOR_NAMES = tuple(name for name, _ in INDICATORS)
