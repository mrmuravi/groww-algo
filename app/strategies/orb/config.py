"""Per-instance configuration model for the ORB strategy."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import Settings
from app.strategies.base import StrategyInstanceConfig


class ORBConfig(BaseModel):
    """Resolved ORB parameters for one strategy instance."""

    strategy_id: str = "orb_nifty"
    index: str = "NIFTY"
    exchange: str = "NSE"
    product: str = "MIS"
    lots: int = Field(default=1, ge=1)
    lot_size_override: int | None = Field(default=None, ge=1)
    strike_offset: int = Field(default=0, ge=0, le=5)

    window_minutes: int = Field(default=15, ge=5, le=60)
    entry_cutoff: str = "14:30"
    square_off_time: str = "15:15"
    candle_interval_min: int = Field(default=5, ge=1, le=30)

    entry_mode: Literal["candle_close", "ltp_buffer"] = "candle_close"
    buffer_pct: float = Field(default=0.0005, ge=0.0, le=0.05)
    volume_multiplier: float = Field(default=1.5, ge=0.0, le=10.0)
    min_close_strength: float = Field(default=0.55, ge=0.0, le=1.0)
    slippage_cap_pct: float = Field(default=0.015, ge=0.0, le=0.10)

    min_range_pct: float = Field(default=0.2, ge=0.0, le=10.0)
    max_range_pct: float = Field(default=1.5, ge=0.1, le=20.0)

    sl_mode: Literal["range", "midpoint"] = "range"
    option_sl_pct: float = Field(default=20.0, ge=1.0, le=80.0)
    risk_reward: float = Field(default=2.0, ge=0.5, le=10.0)
    enable_trailing_sl: bool = True
    max_trades_per_day: int = Field(default=2, ge=1, le=10)
    daily_max_loss: float = Field(default=-2000.0, le=0.0)

    @classmethod
    def from_instance(
        cls,
        instance: StrategyInstanceConfig,
        settings: Settings,
    ) -> ORBConfig:
        """Merge global Settings defaults with per-instance overrides from strategies.json."""
        defaults = {
            "strategy_id": instance.id,
            "index": instance.index,
            "exchange": instance.exchange or settings.orb_exchange,
            "product": instance.product or settings.orb_product,
            "lots": instance.lots,
            "lot_size_override": instance.lot_size_override,
            "strike_offset": instance.strike_offset,
            "window_minutes": settings.orb_window_minutes,
            "entry_cutoff": settings.orb_entry_cutoff,
            "square_off_time": settings.orb_square_off_time,
            "candle_interval_min": settings.orb_candle_interval_min,
            "entry_mode": settings.orb_entry_mode,
            "buffer_pct": settings.orb_buffer_pct,
            "volume_multiplier": settings.orb_volume_multiplier,
            "min_range_pct": settings.orb_min_range_pct,
            "max_range_pct": settings.orb_max_range_pct,
            "sl_mode": settings.orb_sl_mode,
            "option_sl_pct": settings.orb_option_sl_pct,
            "risk_reward": settings.orb_risk_reward,
            "enable_trailing_sl": settings.orb_enable_trailing_sl,
            "max_trades_per_day": settings.orb_max_trades_per_day,
            "daily_max_loss": settings.orb_daily_max_loss,
        }
        merged = {**defaults, **instance.params}
        # Always keep top-level identity/routing fields authoritative
        merged["strategy_id"] = instance.id
        merged["index"] = instance.index
        merged["exchange"] = instance.exchange or settings.orb_exchange
        merged["product"] = instance.product or settings.orb_product
        merged["lots"] = instance.lots
        merged["lot_size_override"] = instance.lot_size_override
        merged["strike_offset"] = instance.strike_offset
        return cls(**merged)
