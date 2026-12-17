"""Pure, timeframe-agnostic technical indicators over finalized bar series."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import fsum, isfinite


@dataclass(frozen=True)
class IndicatorSeries:
    """Values aligned to the input bars, with an explicit per-bar readiness mask."""

    values: tuple[float | None, ...]
    ready: tuple[bool, ...]

    def __post_init__(self) -> None:
        if len(self.values) != len(self.ready):
            raise ValueError("values and ready must have the same length")
        for value, is_ready in zip(self.values, self.ready, strict=True):
            if not isinstance(is_ready, bool):
                raise ValueError("ready entries must be booleans")
            if is_ready != (value is not None):
                raise ValueError("ready must be true exactly when a value is available")
            if value is not None and not isfinite(value):
                raise ValueError("indicator values must be finite")


@dataclass(frozen=True)
class MACDResult:
    macd: IndicatorSeries
    signal: IndicatorSeries
    histogram: IndicatorSeries


@dataclass(frozen=True)
class DMIResult:
    plus_di: IndicatorSeries
    minus_di: IndicatorSeries
    adx: IndicatorSeries


@dataclass(frozen=True)
class SupertrendResult:
    direction: tuple[int | None, ...]
    active_band: IndicatorSeries
    flipped: tuple[bool | None, ...]
    bars_in_trend: tuple[int | None, ...]
    distance_to_band: IndicatorSeries
    ready: tuple[bool, ...]


@dataclass(frozen=True)
class SMAContext:
    sma: IndicatorSeries
    slope_percent: IndicatorSeries
    distance_percent: IndicatorSeries
    distance_atr: IndicatorSeries


def _validate_period(period: int, name: str = "period") -> None:
    if isinstance(period, bool) or not isinstance(period, int) or period < 1:
        raise ValueError(f"{name} must be a positive integer")


def _validate_values(values: Sequence[float], name: str) -> list[float]:
    result = [float(value) for value in values]
    if any(not isfinite(value) for value in result):
        raise ValueError(f"{name} must contain only finite numbers")
    return result


def _validate_ohlc(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
) -> tuple[list[float], list[float], list[float]]:
    high_values = _validate_values(highs, "highs")
    low_values = _validate_values(lows, "lows")
    close_values = _validate_values(closes, "closes")
    if not (len(high_values) == len(low_values) == len(close_values)):
        raise ValueError("highs, lows, and closes must have the same length")
    for index, (high, low, close) in enumerate(
        zip(high_values, low_values, close_values, strict=True)
    ):
        if high < low or close < low or close > high:
            raise ValueError(f"invalid OHLC values at index {index}")
    return high_values, low_values, close_values


def _series(values: list[float | None]) -> IndicatorSeries:
    return IndicatorSeries(
        values=tuple(values),
        ready=tuple(value is not None for value in values),
    )


def _true_ranges(
    highs: list[float],
    lows: list[float],
    closes: list[float],
) -> list[float | None]:
    true_ranges: list[float | None] = [None] * len(closes)
    for index in range(1, len(closes)):
        true_ranges[index] = max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        )
    return true_ranges


def calculate_sma(values: Sequence[float], period: int = 200) -> IndicatorSeries:
    """Calculate an SMA seeded by the first complete window."""
    _validate_period(period)
    data = _validate_values(values, "values")
    result: list[float | None] = [None] * len(data)
    if len(data) >= period:
        window_sum = fsum(data[:period])
        result[period - 1] = window_sum / period
        for index in range(period, len(data)):
            window_sum += data[index] - data[index - period]
            result[index] = window_sum / period
    return _series(result)


def calculate_ema(values: Sequence[float], period: int) -> IndicatorSeries:
    """Calculate an EMA seeded by the first period's simple average."""
    _validate_period(period)
    data = _validate_values(values, "values")
    result: list[float | None] = [None] * len(data)
    if len(data) >= period:
        seed_index = period - 1
        result[seed_index] = fsum(data[:period]) / period
        alpha = 2.0 / (period + 1)
        for index in range(period, len(data)):
            previous = result[index - 1]
            if previous is None:
                raise RuntimeError("EMA seed invariant was violated")
            result[index] = alpha * data[index] + (1.0 - alpha) * previous
    return _series(result)


def _rsi_value(average_gain: float, average_loss: float) -> float:
    if average_gain == 0.0 and average_loss == 0.0:
        return 50.0
    if average_loss == 0.0:
        return 100.0
    if average_gain == 0.0:
        return 0.0
    relative_strength = average_gain / average_loss
    return 100.0 - 100.0 / (1.0 + relative_strength)


def calculate_rsi(closes: Sequence[float], period: int = 14) -> IndicatorSeries:
    """Calculate Wilder RSI; flat windows return neutral RSI 50."""
    _validate_period(period)
    data = _validate_values(closes, "closes")
    result: list[float | None] = [None] * len(data)
    if len(data) <= period:
        return _series(result)

    gains = [0.0] * len(data)
    losses = [0.0] * len(data)
    for index in range(1, len(data)):
        change = data[index] - data[index - 1]
        gains[index] = max(change, 0.0)
        losses[index] = max(-change, 0.0)

    average_gain = fsum(gains[1 : period + 1]) / period
    average_loss = fsum(losses[1 : period + 1]) / period
    result[period] = _rsi_value(average_gain, average_loss)
    for index in range(period + 1, len(data)):
        average_gain = ((period - 1) * average_gain + gains[index]) / period
        average_loss = ((period - 1) * average_loss + losses[index]) / period
        result[index] = _rsi_value(average_gain, average_loss)
    return _series(result)


def calculate_macd(
    closes: Sequence[float],
    *,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> MACDResult:
    """Calculate MACD using SMA-seeded EMAs and an SMA-seeded signal EMA."""
    _validate_period(fast_period, "fast_period")
    _validate_period(slow_period, "slow_period")
    _validate_period(signal_period, "signal_period")
    if fast_period >= slow_period:
        raise ValueError("fast_period must be less than slow_period")

    data = _validate_values(closes, "closes")
    fast = calculate_ema(data, fast_period)
    slow = calculate_ema(data, slow_period)
    macd_values: list[float | None] = [None] * len(data)
    for index, (fast_value, slow_value) in enumerate(
        zip(fast.values, slow.values, strict=True)
    ):
        if fast_value is not None and slow_value is not None:
            macd_values[index] = fast_value - slow_value

    signal_values: list[float | None] = [None] * len(data)
    seed_values: list[float] = []
    alpha = 2.0 / (signal_period + 1)
    for index, macd_value in enumerate(macd_values):
        if macd_value is None:
            seed_values.clear()
            continue
        if len(seed_values) < signal_period:
            seed_values.append(macd_value)
            if len(seed_values) == signal_period:
                signal_values[index] = fsum(seed_values) / signal_period
            continue

        previous = signal_values[index - 1]
        if previous is None:
            raise RuntimeError("MACD signal seed invariant was violated")
        signal_values[index] = alpha * macd_value + (1.0 - alpha) * previous

    histogram_values = [
        macd_value - signal_value
        if macd_value is not None and signal_value is not None
        else None
        for macd_value, signal_value in zip(macd_values, signal_values, strict=True)
    ]
    return MACDResult(
        macd=_series(macd_values),
        signal=_series(signal_values),
        histogram=_series(histogram_values),
    )


def calculate_atr(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> IndicatorSeries:
    """Calculate Wilder ATR; the first true range uses the previous close."""
    _validate_period(period)
    high_values, low_values, close_values = _validate_ohlc(highs, lows, closes)
    true_ranges = _true_ranges(high_values, low_values, close_values)
    result: list[float | None] = [None] * len(close_values)
    if len(close_values) <= period:
        return _series(result)

    initial_ranges = true_ranges[1 : period + 1]
    if any(value is None for value in initial_ranges):
        raise RuntimeError("ATR seed invariant was violated")
    average_range = fsum(value for value in initial_ranges if value is not None) / period
    result[period] = average_range
    for index in range(period + 1, len(close_values)):
        current_range = true_ranges[index]
        if current_range is None:
            raise RuntimeError("ATR true-range invariant was violated")
        average_range = ((period - 1) * average_range + current_range) / period
        result[index] = average_range
    return _series(result)


def calculate_dmi(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    period: int = 14,
) -> DMIResult:
    """Calculate Wilder +DI/-DI and ADX; ADX is strength, not direction."""
    _validate_period(period)
    high_values, low_values, close_values = _validate_ohlc(highs, lows, closes)
    length = len(close_values)
    plus_di: list[float | None] = [None] * length
    minus_di: list[float | None] = [None] * length
    adx: list[float | None] = [None] * length
    if length <= period:
        return DMIResult(_series(plus_di), _series(minus_di), _series(adx))

    true_ranges = _true_ranges(high_values, low_values, close_values)
    plus_moves = [0.0] * length
    minus_moves = [0.0] * length
    for index in range(1, length):
        upward_move = high_values[index] - high_values[index - 1]
        downward_move = low_values[index - 1] - low_values[index]
        if upward_move > downward_move and upward_move > 0.0:
            plus_moves[index] = upward_move
        elif downward_move > upward_move and downward_move > 0.0:
            minus_moves[index] = downward_move

    initial_ranges = true_ranges[1 : period + 1]
    if any(value is None for value in initial_ranges):
        raise RuntimeError("DMI seed invariant was violated")
    smoothed_range = fsum(value for value in initial_ranges if value is not None)
    smoothed_plus = fsum(plus_moves[1 : period + 1])
    smoothed_minus = fsum(minus_moves[1 : period + 1])
    dx: list[float | None] = [None] * length

    def update_di(index: int) -> None:
        if smoothed_range == 0.0:
            positive = negative = 0.0
        else:
            positive = 100.0 * smoothed_plus / smoothed_range
            negative = 100.0 * smoothed_minus / smoothed_range
        plus_di[index] = positive
        minus_di[index] = negative
        denominator = positive + negative
        dx[index] = 0.0 if denominator == 0.0 else 100.0 * abs(positive - negative) / denominator

    update_di(period)
    for index in range(period + 1, length):
        current_range = true_ranges[index]
        if current_range is None:
            raise RuntimeError("DMI true-range invariant was violated")
        smoothed_range = smoothed_range - smoothed_range / period + current_range
        smoothed_plus = smoothed_plus - smoothed_plus / period + plus_moves[index]
        smoothed_minus = smoothed_minus - smoothed_minus / period + minus_moves[index]
        update_di(index)

    first_adx_index = 2 * period - 1
    if first_adx_index < length:
        initial_dx = dx[period : first_adx_index + 1]
        if any(value is None for value in initial_dx):
            raise RuntimeError("ADX seed invariant was violated")
        current_adx = fsum(value for value in initial_dx if value is not None) / period
        adx[first_adx_index] = current_adx
        for index in range(first_adx_index + 1, length):
            current_dx = dx[index]
            if current_dx is None:
                raise RuntimeError("ADX DX invariant was violated")
            current_adx = ((period - 1) * current_adx + current_dx) / period
            adx[index] = current_adx

    return DMIResult(_series(plus_di), _series(minus_di), _series(adx))


def calculate_supertrend(
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    *,
    atr_period: int = 10,
    multiplier: float = 3.0,
) -> SupertrendResult:
    """Calculate a non-repainting Supertrend series from completed bars.

    The first ATR-ready bar initializes bullish. Subsequent bars flip only when
    their close crosses the prior-trend active final band.
    """
    _validate_period(atr_period, "atr_period")
    if not isfinite(multiplier) or multiplier <= 0.0:
        raise ValueError("multiplier must be a positive finite number")
    high_values, low_values, close_values = _validate_ohlc(highs, lows, closes)
    length = len(close_values)
    atr = calculate_atr(high_values, low_values, close_values, atr_period)
    direction: list[int | None] = [None] * length
    active_band: list[float | None] = [None] * length
    flipped: list[bool | None] = [None] * length
    bars_in_trend: list[int | None] = [None] * length
    distance_to_band: list[float | None] = [None] * length

    first_index = atr_period
    if first_index < length:
        first_atr = atr.values[first_index]
        if first_atr is None:
            raise RuntimeError("Supertrend ATR readiness invariant was violated")
        midpoint = (high_values[first_index] + low_values[first_index]) / 2.0
        final_upper = midpoint + multiplier * first_atr
        final_lower = midpoint - multiplier * first_atr
        direction[first_index] = 1
        active_band[first_index] = final_lower
        flipped[first_index] = False
        bars_in_trend[first_index] = 1
        distance_to_band[first_index] = close_values[first_index] - final_lower

        for index in range(first_index + 1, length):
            current_atr = atr.values[index]
            if current_atr is None:
                raise RuntimeError("Supertrend ATR readiness invariant was violated")
            midpoint = (high_values[index] + low_values[index]) / 2.0
            basic_upper = midpoint + multiplier * current_atr
            basic_lower = midpoint - multiplier * current_atr
            previous_close = close_values[index - 1]
            previous_direction = direction[index - 1]
            if previous_direction is None:
                raise RuntimeError("Supertrend direction invariant was violated")

            final_upper = (
                basic_upper
                if basic_upper < final_upper or previous_close > final_upper
                else final_upper
            )
            final_lower = (
                basic_lower
                if basic_lower > final_lower or previous_close < final_lower
                else final_lower
            )
            current_direction = previous_direction
            if previous_direction == 1 and close_values[index] < final_lower:
                current_direction = -1
            elif previous_direction == -1 and close_values[index] > final_upper:
                current_direction = 1

            active = final_lower if current_direction == 1 else final_upper
            direction[index] = current_direction
            active_band[index] = active
            flipped[index] = current_direction != previous_direction
            previous_count = bars_in_trend[index - 1]
            if previous_count is None:
                raise RuntimeError("Supertrend trend-count invariant was violated")
            bars_in_trend[index] = (
                previous_count + 1 if current_direction == previous_direction else 1
            )
            distance_to_band[index] = close_values[index] - active

    ready = tuple(value is not None for value in direction)
    return SupertrendResult(
        direction=tuple(direction),
        active_band=_series(active_band),
        flipped=tuple(flipped),
        bars_in_trend=tuple(bars_in_trend),
        distance_to_band=_series(distance_to_band),
        ready=ready,
    )


def calculate_sma_context(
    closes: Sequence[float],
    *,
    period: int = 200,
    slope_lookback: int = 5,
    atr: IndicatorSeries | None = None,
) -> SMAContext:
    """Calculate an SMA, its slope, and close distance in percent/ATR units."""
    _validate_period(period)
    _validate_period(slope_lookback, "slope_lookback")
    data = _validate_values(closes, "closes")
    if atr is not None and len(atr.values) != len(data):
        raise ValueError("atr must align with closes")

    sma = calculate_sma(data, period)
    slope: list[float | None] = [None] * len(data)
    distance_percent: list[float | None] = [None] * len(data)
    distance_atr: list[float | None] = [None] * len(data)
    for index, average in enumerate(sma.values):
        if average is None:
            continue
        if average != 0.0:
            distance_percent[index] = (data[index] - average) / abs(average) * 100.0
        if atr is not None and atr.ready[index]:
            atr_value = atr.values[index]
            if atr_value is not None and atr_value > 0.0:
                distance_atr[index] = (data[index] - average) / atr_value
        prior_index = index - slope_lookback
        if prior_index >= 0:
            prior_average = sma.values[prior_index]
            if prior_average is not None and prior_average != 0.0:
                slope[index] = (
                    (average - prior_average) / abs(prior_average) * 100.0
                )

    return SMAContext(
        sma=sma,
        slope_percent=_series(slope),
        distance_percent=_series(distance_percent),
        distance_atr=_series(distance_atr),
    )
