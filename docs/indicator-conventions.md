# Technical Indicator Engine

The indicator functions in `app/analysis/indicators.py` are pure calculations over a single ordered close series or OHLC series. Callers must provide bars for one instrument and one timeframe, in chronological order, and should pass finalized bars only. This module does not fetch market data, assign timestamps, detect sessions, generate trade signals, or place orders.

Every `IndicatorSeries` is aligned index-for-index with its input. Values are `None` until the indicator is ready, and the accompanying `ready` tuple is true exactly where a value exists. Inputs must be finite; OHLC inputs must have equal lengths and each close must lie between that bar's low and high. Indicator outputs are not rounded; display rounding belongs at the API/UI boundary.

## Conventions and warmup

- **SMA(n):** arithmetic mean of the first complete `n` closes; first ready at index `n - 1`.
- **EMA(n):** seed with the first `n`-close simple average, then use `alpha = 2 / (n + 1)`; first ready at index `n - 1`.
- **RSI(n):** Wilder average gains/losses over the first `n` close-to-close changes, then Wilder recurrence. First ready at index `n`. All-gain windows return 100, all-loss windows return 0, and a fully flat window returns neutral 50.
- **MACD:** EMA(12) minus EMA(26), with both EMAs SMA-seeded; signal is EMA(9) of ready MACD values, also SMA-seeded; histogram is MACD minus signal. Parameters are configurable, with fast period required to be less than slow period.
- **ATR(n):** true range uses the previous close, so index zero has no true range. Seed with the first `n` true ranges at indices `1..n`, then apply Wilder smoothing; first ready at index `n`.
- **DMI/ADX(n):** directional movement and true range are seeded over indices `1..n` and Wilder-smoothed. +DI and -DI first become ready at index `n`; ADX is seeded from `n` DX values and first becomes ready at index `2n - 1`. ADX measures strength; the relative +DI/-DI values carry directional information.
- **Supertrend:** uses Wilder ATR(10) and multiplier 3 by default. The first ATR-ready bar initializes bullish without marking a flip. Final bands use the prior final band and previous close; a flip requires a strict close cross of the active final band. The result exposes direction, active band, flip flags, bars in trend, signed distance to the band and readiness. It receives no timestamps, so callers map indices to their source bars.
- **SMA context:** provides SMA, slope percentage over a configurable completed-bar lookback, close distance as a percentage of SMA, and optional distance in ATR units. A zero denominator or unready/zero ATR leaves the derived value unavailable.

Warmup counts are per input series. A 200-period daily SMA requires 200 completed daily bars; bars from other timeframes cannot satisfy that requirement. The module intentionally does not resample or infer bars.

## Validation

Focused tests cover warmup boundaries, Wilder recurrences, flat/up/down edge cases, MACD alignment, Supertrend transitions, SMA context and invalid inputs:

```powershell
python -m pytest tests\test_indicators.py
ruff check app\analysis tests\test_indicators.py
```

SMA, EMA, Wilder RSI, ATR and DMI/ADX outputs were also compared with independent pandas rolling/EWM reference calculations using the same documented seed conventions. Pandas is not used by the application code.

Indicator calculations are research features, not validated trading rules. They are not integrated with the ORB runner or the broker execution path.
