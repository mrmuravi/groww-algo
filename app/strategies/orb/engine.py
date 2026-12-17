"""Pure Index Options Opening Range Breakout (ORB) strategy engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from app.strategies.base import IST
from app.strategies.orb.config import ORBConfig

MARKET_OPEN_TIME = time(9, 15, 0)


def parse_hhmm(value: str, default: time) -> time:
    try:
        parts = value.strip().split(":")
        return time(int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) > 2 else 0)
    except Exception:
        return default


def orb_end_time(window_minutes: int) -> time:
    base = datetime(2026, 1, 1, 9, 15, tzinfo=IST) + timedelta(minutes=window_minutes)
    return base.time()


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Candle:
        ts = data["timestamp"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        ts = ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)
        return cls(
            timestamp=ts,
            open=float(data["open"]),
            high=float(data["high"]),
            low=float(data["low"]),
            close=float(data["close"]),
            volume=float(data.get("volume", 0.0)),
        )


@dataclass
class OpeningRange:
    high: float
    low: float
    midpoint: float
    width: float
    width_pct: float
    avg_volume: float
    candle_count: int
    computed_at: str
    filtered_out: bool = False
    filter_reason: str = ""


@dataclass
class OptionPosition:
    direction: str  # "LONG" (CE) or "SHORT" (PE)
    option_type: str  # "CE" or "PE"
    trading_symbol: str
    groww_symbol: str
    expiry_date: str
    strike_price: float
    quantity: int
    entry_spot: float
    spot_sl: float
    spot_breakeven_trigger: float
    spot_target: float
    entry_premium: float
    option_sl: float
    option_breakeven_trigger: float
    option_target: float
    trailing_sl_active: bool
    entry_time: str
    entry_order_id: str
    sl_order_id: str | None = None
    paper: bool = True


@dataclass
class ORBState:
    strategy_id: str
    trading_date: str
    underlying: str
    opening_range: OpeningRange | None = None
    trades_today: int = 0
    long_trades_today: int = 0
    short_trades_today: int = 0
    order_pending: bool = False
    open_position: OptionPosition | None = None
    last_evaluated_candle_ts: str | None = None
    squared_off_today: bool = False
    circuit_breaker_hit: bool = False
    realized_pnl: float = 0.0
    trade_history: list[dict[str, Any]] = field(default_factory=list)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "trading_date": self.trading_date,
            "underlying": self.underlying,
            "opening_range": asdict(self.opening_range) if self.opening_range else None,
            "trades_today": self.trades_today,
            "long_trades_today": self.long_trades_today,
            "short_trades_today": self.short_trades_today,
            "order_pending": self.order_pending,
            "open_position": asdict(self.open_position) if self.open_position else None,
            "last_evaluated_candle_ts": self.last_evaluated_candle_ts,
            "squared_off_today": self.squared_off_today,
            "circuit_breaker_hit": self.circuit_breaker_hit,
            "realized_pnl": round(self.realized_pnl, 2),
            "trade_history": self.trade_history,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ORBState:
        orb_raw = data.get("opening_range")
        pos_raw = data.get("open_position")
        return cls(
            strategy_id=str(data.get("strategy_id", "orb")),
            trading_date=str(data["trading_date"]),
            underlying=str(data["underlying"]),
            opening_range=OpeningRange(**orb_raw) if orb_raw else None,
            trades_today=int(data.get("trades_today", 0)),
            long_trades_today=int(data.get("long_trades_today", 0)),
            short_trades_today=int(data.get("short_trades_today", 0)),
            order_pending=bool(data.get("order_pending", False)),
            open_position=OptionPosition(**pos_raw) if pos_raw else None,
            last_evaluated_candle_ts=data.get("last_evaluated_candle_ts"),
            squared_off_today=bool(data.get("squared_off_today", False)),
            circuit_breaker_hit=bool(data.get("circuit_breaker_hit", False)),
            realized_pnl=float(data.get("realized_pnl", 0.0)),
            trade_history=list(data.get("trade_history", [])),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass(frozen=True)
class EntrySignal:
    action: str  # "BUY_CE", "BUY_PE", or "HOLD"
    reason: str
    spot_price: float = 0.0
    spot_sl: float = 0.0
    spot_breakeven_trigger: float = 0.0
    spot_target: float = 0.0
    candle_ts: str | None = None
    volume_ratio: float | None = None


@dataclass(frozen=True)
class ExitSignal:
    should_exit: bool
    reason: str
    trailing_sl_activated: bool = False
    updated_option_sl: float | None = None
    updated_spot_sl: float | None = None


def compute_opening_range(
    candles: list[Candle],
    *,
    trading_date: date,
    cfg: ORBConfig,
    now_ist: datetime,
) -> OpeningRange | None:
    """Compute Opening Range [09:15, 09:15 + window_minutes) once all ORB bars close."""
    now_local = now_ist.astimezone(IST)
    window_end = orb_end_time(cfg.window_minutes)
    if now_local.time() < window_end:
        return None

    interval = timedelta(minutes=cfg.candle_interval_min)
    orb_bars = [
        c
        for c in candles
        if c.timestamp.astimezone(IST).date() == trading_date
        and MARKET_OPEN_TIME <= c.timestamp.astimezone(IST).time() < window_end
        and (c.timestamp.astimezone(IST) + interval) <= now_local
    ]
    if not orb_bars:
        return None

    expected_bars = max(1, cfg.window_minutes // max(1, cfg.candle_interval_min))
    window_end_dt = datetime.combine(trading_date, window_end, tzinfo=IST)
    # Wait up to 2 minutes past window_end for Groww to publish the final ORB bar
    # so we never permanently lock an incomplete 10-minute range.
    if len(orb_bars) < expected_bars and now_local < (window_end_dt + timedelta(minutes=2)):
        return None

    high = round(max(c.high for c in orb_bars), 2)
    low = round(min(c.low for c in orb_bars), 2)
    midpoint = round((high + low) / 2.0, 2)
    width = round(high - low, 2)
    ref_price = midpoint if midpoint > 0 else high
    width_pct = round((width / ref_price) * 100.0, 4) if ref_price > 0 else 0.0
    avg_vol = round(sum(c.volume for c in orb_bars) / len(orb_bars), 2)

    filtered_out = False
    filter_reason = ""
    if width_pct > cfg.max_range_pct:
        filtered_out = True
        filter_reason = f"RANGE_TOO_WIDE({width_pct:.2f}%>{cfg.max_range_pct:.2f}%)"
    elif width_pct < cfg.min_range_pct:
        filtered_out = True
        filter_reason = f"RANGE_TOO_NARROW({width_pct:.2f}%<{cfg.min_range_pct:.2f}%)"

    return OpeningRange(
        high=high,
        low=low,
        midpoint=midpoint,
        width=width,
        width_pct=width_pct,
        avg_volume=avg_vol,
        candle_count=len(orb_bars),
        computed_at=now_ist.astimezone(IST).isoformat(),
        filtered_out=filtered_out,
        filter_reason=filter_reason,
    )


def _compute_spot_levels(
    *,
    direction: str,
    entry_spot: float,
    opening_range: OpeningRange,
    cfg: ORBConfig,
) -> tuple[float, float, float]:
    """Return (spot_sl, spot_1to1_breakeven_trigger, spot_1to2_target)."""
    if cfg.sl_mode == "midpoint":
        spot_sl = opening_range.midpoint
    else:
        spot_sl = opening_range.low if direction == "LONG" else opening_range.high

    if direction == "LONG":
        risk = max(entry_spot - spot_sl, 0.05)
        be_trigger = round(entry_spot + risk, 2)
        target = round(entry_spot + risk * cfg.risk_reward, 2)
    else:
        risk = max(spot_sl - entry_spot, 0.05)
        be_trigger = round(entry_spot - risk, 2)
        target = round(entry_spot - risk * cfg.risk_reward, 2)

    return round(spot_sl, 2), be_trigger, target


def build_option_risk_levels(
    *,
    entry_premium: float,
    cfg: ORBConfig,
) -> tuple[float, float, float]:
    """Return (option_sl, option_1to1_breakeven_trigger, option_1to2_target)."""
    risk = max(round(entry_premium * (cfg.option_sl_pct / 100.0), 2), 0.05)
    option_sl = round(max(entry_premium - risk, 0.05), 2)
    be_trigger = round(entry_premium + risk, 2)
    target = round(entry_premium + risk * cfg.risk_reward, 2)
    return option_sl, be_trigger, target


def evaluate_entry(
    candles: list[Candle],
    *,
    spot_ltp: float,
    opening_range: OpeningRange | None,
    state: ORBState,
    cfg: ORBConfig,
    now_ist: datetime,
) -> EntrySignal:
    """Evaluate Index Spot ORB entry rules for buying ATM/ITM CE or PE."""
    now_local = now_ist.astimezone(IST)
    window_end = orb_end_time(cfg.window_minutes)
    entry_cutoff = parse_hhmm(cfg.entry_cutoff, time(14, 30))
    square_off = parse_hhmm(cfg.square_off_time, time(15, 15))

    if now_local.time() < window_end:
        return EntrySignal(action="HOLD", reason="WAITING_FOR_ORB_WINDOW")
    if now_local.time() >= square_off or state.squared_off_today:
        return EntrySignal(action="HOLD", reason="PAST_SQUARE_OFF_CUTOFF")
    if now_local.time() > entry_cutoff:
        return EntrySignal(action="HOLD", reason="PAST_ENTRY_CUTOFF_1430_IST")
    if state.order_pending:
        return EntrySignal(action="HOLD", reason="DUPLICATE_ORDER_GUARD_ACTIVE")
    if state.open_position is not None:
        return EntrySignal(action="HOLD", reason="POSITION_ALREADY_OPEN")
    if state.realized_pnl <= cfg.daily_max_loss:
        return EntrySignal(action="HOLD", reason="DAILY_MAX_LOSS_CIRCUIT_BREAKER")
    if state.trades_today >= cfg.max_trades_per_day:
        return EntrySignal(action="HOLD", reason="MAX_TRADES_PER_DAY_REACHED")
    if opening_range is None:
        return EntrySignal(action="HOLD", reason="OPENING_RANGE_UNAVAILABLE")
    if opening_range.filtered_out:
        return EntrySignal(action="HOLD", reason=opening_range.filter_reason)

    if cfg.entry_mode == "ltp_buffer":
        long_trigger = round(opening_range.high * (1.0 + cfg.buffer_pct), 2)
        short_trigger = round(opening_range.low * (1.0 - cfg.buffer_pct), 2)

        if spot_ltp > long_trigger:
            if state.long_trades_today >= 1:
                return EntrySignal(
                    action="HOLD",
                    reason="MAX_LONG_TRADES_REACHED",
                    spot_price=spot_ltp,
                )
            spot_sl, be, tgt = _compute_spot_levels(
                direction="LONG",
                entry_spot=spot_ltp,
                opening_range=opening_range,
                cfg=cfg,
            )
            return EntrySignal(
                action="BUY_CE",
                reason="ORB_LTP_BULLISH_BREAKOUT",
                spot_price=round(spot_ltp, 2),
                spot_sl=spot_sl,
                spot_breakeven_trigger=be,
                spot_target=tgt,
            )

        if spot_ltp < short_trigger:
            if state.short_trades_today >= 1:
                return EntrySignal(
                    action="HOLD",
                    reason="MAX_SHORT_TRADES_REACHED",
                    spot_price=spot_ltp,
                )
            spot_sl, be, tgt = _compute_spot_levels(
                direction="SHORT",
                entry_spot=spot_ltp,
                opening_range=opening_range,
                cfg=cfg,
            )
            return EntrySignal(
                action="BUY_PE",
                reason="ORB_LTP_BEARISH_BREAKDOWN",
                spot_price=round(spot_ltp, 2),
                spot_sl=spot_sl,
                spot_breakeven_trigger=be,
                spot_target=tgt,
            )

        return EntrySignal(
            action="HOLD",
            reason="SPOT_INSIDE_OPENING_RANGE",
            spot_price=round(spot_ltp, 2),
        )

    today = now_local.date()
    interval = timedelta(minutes=cfg.candle_interval_min)
    # Only evaluate COMPLETED post-ORB candles so an in-progress forming bar
    # (e.g. 09:30:05 IST) can never trigger a premature fakeout or stamp last_evaluated_candle_ts.
    post_orb = [
        c
        for c in candles
        if c.timestamp.astimezone(IST).date() == today
        and c.timestamp.astimezone(IST).time() >= window_end
        and (c.timestamp.astimezone(IST) + interval) <= now_local
    ]
    if not post_orb:
        return EntrySignal(
            action="HOLD",
            reason="NO_CLOSED_POST_ORB_CANDLE_YET",
            spot_price=round(spot_ltp, 2),
        )

    latest = post_orb[-1]
    candle_ts = latest.timestamp.astimezone(IST).isoformat()
    if state.last_evaluated_candle_ts == candle_ts:
        return EntrySignal(
            action="HOLD",
            reason="CANDLE_ALREADY_EVALUATED",
            spot_price=latest.close,
            candle_ts=candle_ts,
        )

    # Require volume > volume_multiplier * avg_orb_volume when volume data exists.
    # Spot index feeds (NIFTY / BANKNIFTY / SENSEX) report volume == 0; bypass in that case.
    vol_ratio: float | None = None
    volume_ok = True
    if cfg.volume_multiplier > 0 and opening_range.avg_volume > 0:
        vol_ratio = round(latest.volume / opening_range.avg_volume, 2)
        volume_ok = latest.volume > (opening_range.avg_volume * cfg.volume_multiplier)

    long_trigger = round(opening_range.high * (1.0 + cfg.buffer_pct), 2)
    short_trigger = round(opening_range.low * (1.0 - cfg.buffer_pct), 2)
    bar_range = max(latest.high - latest.low, 0.0)

    if latest.close > long_trigger:
        if state.long_trades_today >= 1:
            return EntrySignal(
                action="HOLD",
                reason="MAX_LONG_TRADES_REACHED",
                spot_price=latest.close,
                candle_ts=candle_ts,
                volume_ratio=vol_ratio,
            )
        if not volume_ok:
            return EntrySignal(
                action="HOLD",
                reason=f"BULLISH_VOLUME_UNCONFIRMED({vol_ratio}x<={cfg.volume_multiplier}x)",
                spot_price=latest.close,
                candle_ts=candle_ts,
                volume_ratio=vol_ratio,
            )
        if cfg.min_close_strength > 0 and bar_range > 0:
            close_pos = (latest.close - latest.low) / bar_range
            if close_pos < cfg.min_close_strength:
                return EntrySignal(
                    action="HOLD",
                    reason=f"WEAK_BULLISH_CLOSE({close_pos:.2f}<{cfg.min_close_strength:.2f})",
                    spot_price=latest.close,
                    candle_ts=candle_ts,
                    volume_ratio=vol_ratio,
                )
        spot_sl, be, tgt = _compute_spot_levels(
            direction="LONG",
            entry_spot=latest.close,
            opening_range=opening_range,
            cfg=cfg,
        )
        return EntrySignal(
            action="BUY_CE",
            reason="ORB_CANDLE_BULLISH_BREAKOUT",
            spot_price=round(latest.close, 2),
            spot_sl=spot_sl,
            spot_breakeven_trigger=be,
            spot_target=tgt,
            candle_ts=candle_ts,
            volume_ratio=vol_ratio,
        )

    if latest.close < short_trigger:
        if state.short_trades_today >= 1:
            return EntrySignal(
                action="HOLD",
                reason="MAX_SHORT_TRADES_REACHED",
                spot_price=latest.close,
                candle_ts=candle_ts,
                volume_ratio=vol_ratio,
            )
        if not volume_ok:
            return EntrySignal(
                action="HOLD",
                reason=f"BEARISH_VOLUME_UNCONFIRMED({vol_ratio}x<={cfg.volume_multiplier}x)",
                spot_price=latest.close,
                candle_ts=candle_ts,
                volume_ratio=vol_ratio,
            )
        if cfg.min_close_strength > 0 and bar_range > 0:
            close_pos = (latest.high - latest.close) / bar_range
            if close_pos < cfg.min_close_strength:
                return EntrySignal(
                    action="HOLD",
                    reason=f"WEAK_BEARISH_CLOSE({close_pos:.2f}<{cfg.min_close_strength:.2f})",
                    spot_price=latest.close,
                    candle_ts=candle_ts,
                    volume_ratio=vol_ratio,
                )
        spot_sl, be, tgt = _compute_spot_levels(
            direction="SHORT",
            entry_spot=latest.close,
            opening_range=opening_range,
            cfg=cfg,
        )
        return EntrySignal(
            action="BUY_PE",
            reason="ORB_CANDLE_BEARISH_BREAKDOWN",
            spot_price=round(latest.close, 2),
            spot_sl=spot_sl,
            spot_breakeven_trigger=be,
            spot_target=tgt,
            candle_ts=candle_ts,
            volume_ratio=vol_ratio,
        )

    return EntrySignal(
        action="HOLD",
        reason="SPOT_INSIDE_OPENING_RANGE",
        spot_price=round(latest.close, 2),
        candle_ts=candle_ts,
        volume_ratio=vol_ratio,
    )


def evaluate_exit(
    position: OptionPosition,
    *,
    spot_ltp: float,
    option_ltp: float,
    now_ist: datetime,
    cfg: ORBConfig,
    realized_pnl: float = 0.0,
) -> ExitSignal:
    """Evaluate 15:15 IST square-off, intratrade max loss, 1:1 TSL, option/spot SL, and 1:2 TP."""
    now_local = now_ist.astimezone(IST)
    square_off = parse_hhmm(cfg.square_off_time, time(15, 15))

    if now_local.time() >= square_off:
        return ExitSignal(
            should_exit=True,
            reason=f"HARD_SQUARE_OFF_{square_off.strftime('%H%M')}_IST",
        )

    unrealized_pnl = calculate_option_pnl(position, option_ltp)
    if (realized_pnl + unrealized_pnl) <= cfg.daily_max_loss:
        return ExitSignal(
            should_exit=True,
            reason="DAILY_MAX_LOSS_INTRATRADE_STOP",
        )

    tsl_activated = False
    effective_opt_sl = position.option_sl
    effective_spot_sl = position.spot_sl

    if cfg.enable_trailing_sl and not position.trailing_sl_active:
        reached_opt_1to1 = option_ltp >= position.option_breakeven_trigger
        reached_spot_1to1 = (
            spot_ltp >= position.spot_breakeven_trigger
            if position.direction == "LONG"
            else spot_ltp <= position.spot_breakeven_trigger
        )
        if reached_opt_1to1 or reached_spot_1to1:
            tsl_activated = True
            effective_opt_sl = position.entry_premium
            effective_spot_sl = position.entry_spot

    hit_opt_tp = option_ltp >= position.option_target
    hit_spot_tp = (
        spot_ltp >= position.spot_target
        if position.direction == "LONG"
        else spot_ltp <= position.spot_target
    )
    if hit_opt_tp or hit_spot_tp:
        return ExitSignal(
            should_exit=True,
            reason="TARGET_1TO2_HIT",
            trailing_sl_activated=tsl_activated,
            updated_option_sl=effective_opt_sl if tsl_activated else None,
            updated_spot_sl=effective_spot_sl if tsl_activated else None,
        )

    if option_ltp <= effective_opt_sl:
        tsl_on = position.trailing_sl_active or tsl_activated
        reason = "TRAILING_SL_BREAKEVEN_HIT" if tsl_on else "OPTION_PREMIUM_SL_HIT"
        return ExitSignal(
            should_exit=True,
            reason=reason,
            trailing_sl_activated=tsl_activated,
            updated_option_sl=effective_opt_sl if tsl_activated else None,
            updated_spot_sl=effective_spot_sl if tsl_activated else None,
        )

    spot_invalidated = (
        spot_ltp <= effective_spot_sl
        if position.direction == "LONG"
        else spot_ltp >= effective_spot_sl
    )
    if spot_invalidated:
        tsl_on = position.trailing_sl_active or tsl_activated
        reason = "SPOT_TRAILING_SL_HIT" if tsl_on else "SPOT_INVALIDATION_SL_HIT"
        return ExitSignal(
            should_exit=True,
            reason=reason,
            trailing_sl_activated=tsl_activated,
            updated_option_sl=effective_opt_sl if tsl_activated else None,
            updated_spot_sl=effective_spot_sl if tsl_activated else None,
        )

    return ExitSignal(
        should_exit=False,
        reason="TRAILING_SL_MOVED_TO_BREAKEVEN" if tsl_activated else "HOLD_POSITION",
        trailing_sl_activated=tsl_activated,
        updated_option_sl=effective_opt_sl if tsl_activated else None,
        updated_spot_sl=effective_spot_sl if tsl_activated else None,
    )


def calculate_option_pnl(position: OptionPosition, exit_premium: float) -> float:
    """Compute realized P&L in INR for a long option position."""
    return round((exit_premium - position.entry_premium) * position.quantity, 2)
