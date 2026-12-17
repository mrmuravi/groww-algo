from __future__ import annotations

import pytest

from app.analysis.indicators import (
    calculate_atr,
    calculate_dmi,
    calculate_ema,
    calculate_macd,
    calculate_rsi,
    calculate_sma,
    calculate_sma_context,
    calculate_supertrend,
)


def test_sma_and_ema_use_complete_simple_average_seed() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0]

    sma = calculate_sma(values, period=3)
    ema = calculate_ema(values, period=3)

    assert sma.values == (None, None, 2.0, 3.0, 4.0)
    assert ema.values == (None, None, 2.0, 3.0, 4.0)
    assert sma.ready == (False, False, True, True, True)


def test_rsi_wilder_warmup_flat_and_directional_edges() -> None:
    rising = calculate_rsi([float(value) for value in range(1, 16)], period=14)
    falling = calculate_rsi([float(value) for value in range(15, 0, -1)], period=14)
    flat = calculate_rsi([5.0] * 15, period=14)
    one_loss = calculate_rsi([float(value) for value in range(1, 16)] + [14.0], period=14)

    assert rising.values[:14] == (None,) * 14
    assert rising.values[14] == 100.0
    assert falling.values[14] == 0.0
    assert flat.values[14] == 50.0
    assert one_loss.values[15] == pytest.approx(100.0 - 100.0 / 14.0)


def test_macd_signal_waits_for_complete_macd_window() -> None:
    result = calculate_macd(
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        fast_period=2,
        slow_period=3,
        signal_period=2,
    )

    assert result.macd.values[:2] == (None, None)
    assert result.macd.values[2] == pytest.approx(0.5)
    assert result.signal.values[:3] == (None, None, None)
    assert result.signal.values[3] == pytest.approx(0.5)
    assert result.histogram.values[3] == pytest.approx(0.0)


def test_atr_and_dmi_use_wilder_smoothing_and_separate_strength_from_direction() -> None:
    highs = [10.0, 11.0, 12.0, 13.0]
    lows = [8.0, 9.0, 10.0, 11.0]
    closes = [9.0, 10.0, 11.0, 12.0]

    atr = calculate_atr(highs, lows, closes, period=2)
    dmi = calculate_dmi(highs, lows, closes, period=2)

    assert atr.values == (None, None, 2.0, 2.0)
    assert dmi.plus_di.values[2] == pytest.approx(50.0)
    assert dmi.minus_di.values[2] == pytest.approx(0.0)
    assert dmi.adx.values[:3] == (None, None, None)
    assert dmi.adx.values[3] == pytest.approx(100.0)


def test_supertrend_initializes_after_atr_and_marks_only_actual_flips() -> None:
    highs = [10.0, 11.0, 12.0, 13.0, 13.0]
    lows = [8.0, 9.0, 10.0, 11.0, 9.0]
    closes = [9.0, 10.0, 11.0, 12.0, 9.5]

    result = calculate_supertrend(
        highs,
        lows,
        closes,
        atr_period=2,
        multiplier=1.0,
    )

    assert result.ready == (False, False, True, True, True)
    assert result.direction == (None, None, 1, 1, -1)
    assert result.flipped == (None, None, False, False, True)
    assert result.bars_in_trend == (None, None, 1, 2, 1)


def test_sma_context_returns_slope_and_distance_only_when_ready() -> None:
    closes = [float(value) for value in range(1, 206)]
    highs = [value + 1.0 for value in closes]
    lows = [value - 1.0 for value in closes]
    atr = calculate_atr(highs, lows, closes, period=1)

    context = calculate_sma_context(
        closes,
        period=200,
        slope_lookback=2,
        atr=atr,
    )

    assert context.sma.values[198] is None
    assert context.sma.values[199] == pytest.approx(100.5)
    assert context.slope_percent.values[201] == pytest.approx(2.0 / 100.5 * 100.0)
    assert context.distance_percent.values[199] == pytest.approx(99.5 / 100.5 * 100.0)
    assert context.distance_atr.values[199] == pytest.approx(49.75)


def test_indicator_inputs_reject_invalid_ohlc_and_periods() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        calculate_sma([1.0, 2.0], period=0)
    with pytest.raises(ValueError, match="invalid OHLC"):
        calculate_atr([1.0], [2.0], [1.5], period=1)
    with pytest.raises(ValueError, match="same length"):
        calculate_dmi([1.0, 2.0], [0.0], [0.5], period=1)
