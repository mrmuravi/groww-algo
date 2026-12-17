"""Unit tests for the pure Index Options ORB strategy engine."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app.strategies.base import IST
from app.strategies.orb.config import ORBConfig
from app.strategies.orb.engine import (
    Candle,
    OpeningRange,
    OptionPosition,
    ORBState,
    build_option_risk_levels,
    calculate_option_pnl,
    compute_opening_range,
    evaluate_entry,
    evaluate_exit,
)


def _cfg(**overrides: object) -> ORBConfig:
    return ORBConfig(**overrides)


def _bar(
    hh: int,
    mm: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    vol: float = 1000.0,
) -> Candle:
    return Candle(
        timestamp=datetime(2026, 12, 16, hh, mm, tzinfo=IST),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=vol,
    )


def test_opening_range_15min_and_range_filters() -> None:
    cfg = _cfg(window_minutes=15, min_range_pct=0.2, max_range_pct=1.5)
    t_day = date(2026, 12, 16)
    t_0929 = datetime(2026, 12, 16, 9, 29, tzinfo=IST)
    t_0930 = datetime(2026, 12, 16, 9, 30, tzinfo=IST)
    candles = [
        _bar(9, 15, 24060, 24100, 24030, 24080, 1000),
        _bar(9, 20, 24080, 24120, 24040, 24090, 1200),
        _bar(9, 25, 24090, 24110, 24020, 24075, 800),
    ]

    assert compute_opening_range(candles, trading_date=t_day, cfg=cfg, now_ist=t_0929) is None

    orb = compute_opening_range(candles, trading_date=t_day, cfg=cfg, now_ist=t_0930)
    assert orb is not None
    assert orb.high == 24120.0
    assert orb.low == 24020.0
    assert orb.midpoint == 24070.0
    assert orb.avg_volume == 1000.0
    assert orb.filtered_out is False

    # Incomplete ORB (only 2 of 3 bars at 09:30:05) must wait before locking
    partial_orb = compute_opening_range(
        candles[:2],
        trading_date=t_day,
        cfg=cfg,
        now_ist=datetime(2026, 12, 16, 9, 30, 5, tzinfo=IST),
    )
    assert partial_orb is None

    # After 2-minute grace window (09:32), single-bar wide/tight filters apply cleanly
    t_0932 = datetime(2026, 12, 16, 9, 32, tzinfo=IST)
    wide = [_bar(9, 15, 24000, 24500, 24000, 24400, 1000)]
    wide_orb = compute_opening_range(wide, trading_date=t_day, cfg=cfg, now_ist=t_0932)
    assert wide_orb is not None and wide_orb.filtered_out is True
    assert "RANGE_TOO_WIDE" in wide_orb.filter_reason

    tight = [_bar(9, 15, 24000, 24020, 24000, 24010, 1000)]
    tight_orb = compute_opening_range(tight, trading_date=t_day, cfg=cfg, now_ist=t_0932)
    assert tight_orb is not None and tight_orb.filtered_out is True
    assert "RANGE_TOO_NARROW" in tight_orb.filter_reason


def test_candle_close_entry_with_volume_and_zero_volume_index_feed() -> None:
    cfg = _cfg(entry_mode="candle_close", volume_multiplier=1.5)
    orb = OpeningRange(
        high=24120.0,
        low=24020.0,
        midpoint=24070.0,
        width=100.0,
        width_pct=0.415,
        avg_volume=1000.0,
        candle_count=3,
        computed_at="2026-12-16T09:30:00+05:30",
    )
    state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
    )
    now = datetime(2026, 12, 16, 9, 35, tzinfo=IST)

    weak_candles = [_bar(9, 30, 24100, 24150, 24090, 24140, 1200)]
    sig_weak = evaluate_entry(
        weak_candles,
        spot_ltp=24140.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_weak.action == "HOLD"
    assert "VOLUME_UNCONFIRMED" in sig_weak.reason

    strong_candles = [_bar(9, 30, 24100, 24155, 24090, 24145, 1800)]
    sig_ok = evaluate_entry(
        strong_candles,
        spot_ltp=24145.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_ok.action == "BUY_CE"
    assert sig_ok.spot_sl == 24020.0
    assert sig_ok.spot_target == 24145.0 + 2.0 * (24145.0 - 24020.0)

    zero_vol_orb = OpeningRange(**{**orb.__dict__, "avg_volume": 0.0})
    zero_vol_candles = [_bar(9, 30, 24100, 24155, 24090, 24145, 0.0)]
    sig_idx = evaluate_entry(
        zero_vol_candles,
        spot_ltp=24145.0,
        opening_range=zero_vol_orb,
        state=state,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_idx.action == "BUY_CE"


def test_ltp_buffer_mode_and_midpoint_sl() -> None:
    cfg = _cfg(entry_mode="ltp_buffer", buffer_pct=0.0005, sl_mode="midpoint")
    orb = OpeningRange(
        high=24120.0,
        low=24020.0,
        midpoint=24070.0,
        width=100.0,
        width_pct=0.415,
        avg_volume=0.0,
        candle_count=3,
        computed_at="2026-12-16T09:30:00+05:30",
    )
    state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
    )
    now = datetime(2026, 12, 16, 9, 40, tzinfo=IST)

    sig_hold = evaluate_entry(
        [],
        spot_ltp=24010.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_hold.action == "HOLD"

    sig_pe = evaluate_entry(
        [],
        spot_ltp=24000.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_pe.action == "BUY_PE"
    assert sig_pe.spot_sl == 24070.0
    assert sig_pe.spot_target == 24000.0 - 2.0 * (24070.0 - 24000.0)


def test_entry_guards_max_trades_cutoff_circuit_breaker_duplicate() -> None:
    cfg = _cfg(entry_mode="ltp_buffer", max_trades_per_day=2, daily_max_loss=-2000.0)
    orb = OpeningRange(
        high=24120.0,
        low=24020.0,
        midpoint=24070.0,
        width=100.0,
        width_pct=0.415,
        avg_volume=0.0,
        candle_count=3,
        computed_at="2026-12-16T09:30:00+05:30",
    )
    now = datetime(2026, 12, 16, 10, 0, tzinfo=IST)

    base_state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
    )
    late_sig = evaluate_entry(
        [],
        spot_ltp=24150.0,
        opening_range=orb,
        state=base_state,
        cfg=cfg,
        now_ist=datetime(2026, 12, 16, 14, 31, tzinfo=IST),
    )
    assert late_sig.action == "HOLD" and late_sig.reason == "PAST_ENTRY_CUTOFF_1430_IST"

    dup_state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
        order_pending=True,
    )
    dup_sig = evaluate_entry(
        [],
        spot_ltp=24150.0,
        opening_range=orb,
        state=dup_state,
        cfg=cfg,
        now_ist=now,
    )
    assert dup_sig.action == "HOLD" and dup_sig.reason == "DUPLICATE_ORDER_GUARD_ACTIVE"

    loss_state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
        realized_pnl=-2100.0,
    )
    loss_sig = evaluate_entry(
        [],
        spot_ltp=24150.0,
        opening_range=orb,
        state=loss_state,
        cfg=cfg,
        now_ist=now,
    )
    assert loss_sig.action == "HOLD" and loss_sig.reason == "DAILY_MAX_LOSS_CIRCUIT_BREAKER"

    long_done = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        opening_range=orb,
        trades_today=1,
        long_trades_today=1,
    )
    sig_long2 = evaluate_entry(
        [],
        spot_ltp=24150.0,
        opening_range=orb,
        state=long_done,
        cfg=cfg,
        now_ist=now,
    )
    assert sig_long2.action == "HOLD" and sig_long2.reason == "MAX_LONG_TRADES_REACHED"


def test_exits_trailing_sl_breakeven_target_option_sl_and_1515_square_off() -> None:
    cfg = _cfg(option_sl_pct=20.0, risk_reward=2.0, enable_trailing_sl=True)
    opt_sl, opt_be, opt_tp = build_option_risk_levels(entry_premium=150.0, cfg=cfg)
    assert (opt_sl, opt_be, opt_tp) == (120.0, 180.0, 210.0)

    pos = OptionPosition(
        direction="LONG",
        option_type="CE",
        trading_symbol="NIFTY26D2224150CE",
        groww_symbol="NSE-NIFTY-22Dec26-24150-CE",
        expiry_date="2026-12-22",
        strike_price=24150.0,
        quantity=65,
        entry_spot=24145.0,
        spot_sl=24020.0,
        spot_breakeven_trigger=24270.0,
        spot_target=24395.0,
        entry_premium=150.0,
        option_sl=opt_sl,
        option_breakeven_trigger=opt_be,
        option_target=opt_tp,
        trailing_sl_active=False,
        entry_time="2026-12-16T09:30:00+05:30",
        entry_order_id="PAPER-1",
    )
    t_mid = datetime(2026, 12, 16, 10, 0, tzinfo=IST)

    sig_tsl = evaluate_exit(pos, spot_ltp=24220.0, option_ltp=181.0, now_ist=t_mid, cfg=cfg)
    assert sig_tsl.should_exit is False
    assert sig_tsl.trailing_sl_activated is True
    assert sig_tsl.updated_option_sl == 150.0

    pos.trailing_sl_active = True
    pos.option_sl = 150.0
    sig_be = evaluate_exit(pos, spot_ltp=24150.0, option_ltp=149.5, now_ist=t_mid, cfg=cfg)
    assert sig_be.should_exit is True
    assert sig_be.reason == "TRAILING_SL_BREAKEVEN_HIT"

    sig_tp = evaluate_exit(pos, spot_ltp=24300.0, option_ltp=211.0, now_ist=t_mid, cfg=cfg)
    assert sig_tp.should_exit is True and sig_tp.reason == "TARGET_1TO2_HIT"
    assert calculate_option_pnl(pos, 211.0) == round((211.0 - 150.0) * 65, 2)

    sig_sq = evaluate_exit(
        pos,
        spot_ltp=24180.0,
        option_ltp=165.0,
        now_ist=datetime(2026, 12, 16, 15, 15, tzinfo=IST) + timedelta(seconds=1),
        cfg=cfg,
    )
    assert sig_sq.should_exit is True and "1515_IST" in sig_sq.reason

    # Intratrade unrealized loss pushing total day loss past daily_max_loss triggers immediate stop
    sig_daily = evaluate_exit(
        pos,
        spot_ltp=24150.0,
        option_ltp=140.0,  # -650 unrealized
        now_ist=t_mid,
        cfg=_cfg(daily_max_loss=-2000.0),
        realized_pnl=-1500.0,  # -1500 + -650 = -2150 <= -2000
    )
    assert sig_daily.should_exit is True
    assert sig_daily.reason == "DAILY_MAX_LOSS_INTRATRADE_STOP"


def test_forming_candle_ignored_and_weak_wick_rejected() -> None:
    cfg = _cfg(entry_mode="candle_close", buffer_pct=0.0005, min_close_strength=0.55)
    orb = OpeningRange(
        high=24120.0,
        low=24020.0,
        midpoint=24070.0,
        width=100.0,
        width_pct=0.415,
        avg_volume=0.0,
        candle_count=3,
        computed_at="2026-12-16T09:30:00+05:30",
    )
    state = ORBState(
        strategy_id="orb_sensex",
        trading_date="2026-12-16",
        underlying="SENSEX",
        opening_range=orb,
    )

    # At 09:30:05 IST, the 09:30 bar is still forming -> MUST NOT enter or stamp candle_ts
    forming_bar = [_bar(9, 30, 24110, 24160, 24105, 24155, 0.0)]
    sig_forming = evaluate_entry(
        forming_bar,
        spot_ltp=24155.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=datetime(2026, 12, 16, 9, 30, 5, tzinfo=IST),
    )
    assert sig_forming.action == "HOLD"
    assert sig_forming.reason == "NO_CLOSED_POST_ORB_CANDLE_YET"
    assert sig_forming.candle_ts is None

    # At 09:35:00 IST, a long upper-wick rejection candle (close in lower 30%) is filtered out
    wick_bar = [_bar(9, 30, 24120, 24250, 24110, 24145, 0.0)]  # (145-110)/(250-110)=0.25 < 0.55
    sig_wick = evaluate_entry(
        wick_bar,
        spot_ltp=24145.0,
        opening_range=orb,
        state=state,
        cfg=cfg,
        now_ist=datetime(2026, 12, 16, 9, 35, 0, tzinfo=IST),
    )
    assert sig_wick.action == "HOLD"
    assert "WEAK_BULLISH_CLOSE" in sig_wick.reason
