"""Shared models, protocols, and broker adapters for multi-strategy execution."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from growwapi import GrowwAPI
from pydantic import BaseModel, Field

from app.brokers.groww_client import OptionContract

IST = ZoneInfo("Asia/Kolkata")

SupportedIndex = Literal["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]


def now_ist() -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata (IST)."""
    return datetime.now(IST)


class StrategyInstanceConfig(BaseModel):
    """Per-strategy setup entry loaded from config/strategies.json."""

    id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    strategy: str = Field(min_length=1)
    enabled: bool = True
    index: SupportedIndex = "NIFTY"
    exchange: str = "NSE"
    product: str = "MIS"
    lots: int = Field(default=1, ge=1)
    lot_size_override: int | None = Field(default=None, ge=1)
    strike_offset: int = Field(default=0, ge=0, le=5)
    params: dict[str, Any] = Field(default_factory=dict)

    def resolve_quantity(self, contract_lot_size: int) -> int:
        """Compute total order quantity = lots * (lot_size_override or Groww contract lot_size)."""
        effective_lot_size = self.lot_size_override or contract_lot_size
        return self.lots * effective_lot_size


class StrategiesSetupFile(BaseModel):
    """Root schema for config/strategies.json."""

    strategies: list[StrategyInstanceConfig] = Field(default_factory=list)


class OptionsBrokerAdapter(Protocol):
    def get_spot_candles(
        self,
        *,
        underlying: str,
        start_dt: datetime,
        end_dt: datetime,
        interval_min: int = 5,
        exchange: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def get_ltp(self, *, exchange_trading_symbol: str, segment: str) -> float: ...

    def resolve_option_contract(
        self,
        *,
        underlying: str,
        spot_price: float,
        option_type: str,
        as_of_date: date,
        strike_offset: int = 0,
        exchange: str | None = None,
    ) -> OptionContract: ...

    def place_option_order(
        self,
        *,
        contract: OptionContract,
        transaction_type: str,
        quantity: int,
        reference_price: float,
        order_type: str = GrowwAPI.ORDER_TYPE_MARKET,
        price: float | None = None,
        trigger_price: float | None = None,
        product: str | None = None,
        reason: str = "",
        verify_fill: bool = False,
    ) -> dict[str, Any]: ...

    def cancel_option_order(
        self, *, order_id: str, segment: str = GrowwAPI.SEGMENT_FNO
    ) -> dict[str, Any]: ...


class StrategyRunnerProtocol(Protocol):
    strategy_id: str
    instance_config: StrategyInstanceConfig

    def run_tick(self) -> str: ...

    def get_state_dict(self) -> dict[str, Any]: ...

    def simulate(self) -> dict[str, Any]: ...
