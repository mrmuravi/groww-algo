from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pyotp
from growwapi import GrowwAPI

from app.core.config import Settings
from app.core.runtime import is_live_orders_enabled

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

INTERVAL_MAP: dict[int, str] = {
    1: GrowwAPI.CANDLE_INTERVAL_MIN_1,
    2: GrowwAPI.CANDLE_INTERVAL_MIN_2,
    3: GrowwAPI.CANDLE_INTERVAL_MIN_3,
    5: GrowwAPI.CANDLE_INTERVAL_MIN_5,
    10: GrowwAPI.CANDLE_INTERVAL_MIN_10,
    15: GrowwAPI.CANDLE_INTERVAL_MIN_15,
    30: GrowwAPI.CANDLE_INTERVAL_MIN_30,
}

SPOT_GROWW_SYMBOLS: dict[str, str] = {
    "NIFTY": "NSE-NIFTY",
    "BANKNIFTY": "NSE-BANKNIFTY",
    "FINNIFTY": "NSE-FINNIFTY",
    "MIDCPNIFTY": "NSE-MIDCPNIFTY",
    "SENSEX": "BSE-SENSEX",
}


class GrowwClient(Protocol):
    def get_user_profile(self) -> dict[str, Any]: ...


TokenProvider = Callable[..., object]
ClientFactory = Callable[[str], GrowwClient]
TotpFactory = Callable[[str], pyotp.TOTP]


class BrokerConfigurationError(RuntimeError):
    """Raised when Groww credentials are missing or invalid for the selected flow."""


class BrokerNotAuthenticatedError(RuntimeError):
    """Raised when an authenticated Groww client is required but unavailable."""


class MarketDataAccessError(RuntimeError):
    """Raised when Groww live/historical market data access is forbidden or unavailable."""


class OrderRejectedError(RuntimeError):
    """Raised when Groww rejects, cancels, or fails an order submission."""


@dataclass(frozen=True)
class OptionContract:
    trading_symbol: str
    groww_symbol: str
    exchange: str
    segment: str
    underlying_symbol: str
    expiry_date: str
    strike_price: float
    option_type: str  # "CE" or "PE"
    lot_size: int
    tick_size: float = 0.05

    @property
    def exchange_trading_symbol(self) -> str:
        return f"{self.exchange}_{self.trading_symbol}"


def round_to_tick(price: float, tick_size: float = 0.05) -> float:
    """Round an order/trigger price to the nearest valid exchange tick multiple."""
    tick = tick_size if tick_size and tick_size > 0 else 0.05
    rounded = round(round(float(price) / tick) * tick, 4)
    return max(tick, rounded)


def _retry_with_backoff(
    operation: Callable[[], Any],
    *,
    retries: int = 3,
    base_delay: float = 0.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            return operation()
        except Exception as exc:
            msg = str(exc).lower()
            if "forbidden" in msg or "unauthori" in msg or "authentication" in msg:
                raise
            last_exc = exc
            if attempt < retries - 1:
                delay = base_delay * (2**attempt)
                logger.warning(
                    "Groww API call failed (%s); retrying in %.2fs (%d/%d).",
                    type(exc).__name__,
                    delay,
                    attempt + 1,
                    retries,
                )
                sleep_fn(delay)
    assert last_exc is not None
    raise last_exc


def select_option_contract_from_records(
    records: list[dict[str, Any]],
    *,
    underlying: str,
    spot_price: float,
    option_type: str,
    as_of_date: date,
    exchange: str = "NSE",
    strike_offset: int = 0,
) -> OptionContract:
    """Resolve the nearest-expiry ATM or ITM option contract from instrument rows.

    - strike_offset = 0: ATM (closest strike to spot_price)
    - strike_offset > 0: N steps ITM (lower strike for CE, higher strike for PE)
    """
    opt_type = option_type.upper()
    if opt_type not in ("CE", "PE"):
        raise ValueError(f"option_type must be 'CE' or 'PE', got {option_type!r}")

    as_of_iso = as_of_date.isoformat()
    filtered: list[dict[str, Any]] = []
    for row in records:
        if str(row.get("exchange", "")).upper() != exchange.upper():
            continue
        if str(row.get("segment", "")).upper() != GrowwAPI.SEGMENT_FNO:
            continue
        if str(row.get("underlying_symbol", "")).upper() != underlying.upper():
            continue
        if str(row.get("instrument_type", "")).upper() != opt_type:
            continue
        expiry = str(row.get("expiry_date", "")).strip()
        if not expiry or expiry < as_of_iso:
            continue
        try:
            strike = float(row["strike_price"])
            lot_size = int(float(row["lot_size"]))
        except (KeyError, TypeError, ValueError):
            continue
        if lot_size <= 0:
            continue
        try:
            raw_tick = float(row.get("tick_size", 0.05) or 0.05)
            tick_size = raw_tick if raw_tick > 0 else 0.05
        except (TypeError, ValueError):
            tick_size = 0.05
        filtered.append(
            {
                "trading_symbol": str(row["trading_symbol"]),
                "groww_symbol": str(row.get("groww_symbol") or row["trading_symbol"]),
                "exchange": exchange.upper(),
                "segment": GrowwAPI.SEGMENT_FNO,
                "underlying_symbol": underlying.upper(),
                "expiry_date": expiry,
                "strike_price": strike,
                "option_type": opt_type,
                "lot_size": lot_size,
                "tick_size": tick_size,
            }
        )

    if not filtered:
        raise ValueError(
            f"No active {underlying} {opt_type} FNO contracts found on/after {as_of_iso}."
        )

    nearest_expiry = min(item["expiry_date"] for item in filtered)
    expiry_chain = sorted(
        (item for item in filtered if item["expiry_date"] == nearest_expiry),
        key=lambda item: item["strike_price"],
    )

    atm_index = min(
        range(len(expiry_chain)),
        key=lambda idx: abs(expiry_chain[idx]["strike_price"] - spot_price),
    )

    if opt_type == "CE":
        target_index = max(0, atm_index - strike_offset)
    else:
        target_index = min(len(expiry_chain) - 1, atm_index + strike_offset)

    chosen = expiry_chain[target_index]
    return OptionContract(**chosen)


class GrowwBrokerClient:
    """Authentication, instrument master, market-data, and safety-gated order adapter."""

    def __init__(
        self,
        settings: Settings,
        *,
        token_provider: TokenProvider | None = None,
        client_factory: ClientFactory | None = None,
        totp_factory: TotpFactory | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._token_provider = token_provider or GrowwAPI.get_access_token
        self._client_factory = client_factory or GrowwAPI
        self._totp_factory = totp_factory or pyotp.TOTP
        self._sleep_fn = sleep_fn
        self._client: Any | None = None
        self._instrument_records: list[dict[str, Any]] | None = None
        self._token_session_date: date | None = None

    @staticmethod
    def _session_date_for_ist(now: datetime | None = None) -> date:
        """Groww tokens reset daily at 06:00 IST; map timestamps to their 06:00-based session."""
        current = (now or datetime.now(IST)).astimezone(IST)
        return (current - timedelta(hours=6)).date()

    @property
    def is_authenticated(self) -> bool:
        return self._client is not None

    def ensure_fresh_session(self, now: datetime | None = None) -> bool:
        """Re-authenticate via TOTP and refresh instruments whenever 06:00 IST is crossed."""
        target_session = self._session_date_for_ist(now)
        if self._client is None or self._token_session_date != target_session:
            logger.info(
                "Refreshing Groww auth session for 06:00-IST epoch %s (previous=%s).",
                target_session.isoformat(),
                self._token_session_date.isoformat() if self._token_session_date else "none",
            )
            self.authenticate(now=now)
            self._instrument_records = None
            return True
        return False

    def _require_client(self) -> Any:
        if self._client is None:
            raise BrokerNotAuthenticatedError("Authenticate before calling Groww broker APIs")
        return self._client

    def authenticate(self, now: datetime | None = None) -> None:
        if self._settings.groww_auth_mode == "api_key":
            api_key = self._settings.groww_api_key.get_secret_value()
            api_secret = self._settings.groww_api_secret.get_secret_value()
            if not api_key or not api_secret:
                raise BrokerConfigurationError(
                    "GROWW_API_KEY and GROWW_API_SECRET are required for api_key authentication"
                )
            token = self._token_provider(api_key=api_key, secret=api_secret)
        else:
            totp_token = self._settings.groww_totp_token.get_secret_value()
            totp_secret = self._settings.groww_totp_secret.get_secret_value()
            if not totp_token or not totp_secret:
                raise BrokerConfigurationError(
                    "GROWW_TOTP_TOKEN and GROWW_TOTP_SECRET are required for totp authentication"
                )
            totp = self._totp_factory(totp_secret).now()
            token = self._token_provider(api_key=totp_token, totp=totp)

        if not isinstance(token, str) or not token:
            raise BrokerConfigurationError("Groww SDK returned an empty or invalid access token")
        self._client = self._client_factory(token)
        self._token_session_date = self._session_date_for_ist(now)

    def get_user_profile(self) -> dict[str, Any]:
        client = self._require_client()
        return client.get_user_profile()

    def load_instruments(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if self._instrument_records is not None and not force_refresh:
            return self._instrument_records
        client = self._require_client()
        df = _retry_with_backoff(client.get_all_instruments, sleep_fn=self._sleep_fn)
        self._instrument_records = df.to_dict(orient="records")
        return self._instrument_records

    def resolve_option_contract(
        self,
        *,
        underlying: str,
        spot_price: float,
        option_type: str,
        as_of_date: date,
        strike_offset: int = 0,
        exchange: str | None = None,
    ) -> OptionContract:
        records = self.load_instruments()
        return select_option_contract_from_records(
            records,
            underlying=underlying,
            spot_price=spot_price,
            option_type=option_type,
            as_of_date=as_of_date,
            exchange=exchange or self._settings.orb_exchange,
            strike_offset=strike_offset,
        )

    def get_spot_candles(
        self,
        *,
        underlying: str,
        start_dt: datetime,
        end_dt: datetime,
        interval_min: int = 5,
        exchange: str | None = None,
    ) -> list[dict[str, Any]]:
        client = self._require_client()
        resolved_exchange = (exchange or self._settings.orb_exchange).upper()
        groww_symbol = SPOT_GROWW_SYMBOLS.get(
            underlying.upper(),
            f"{resolved_exchange}-{underlying.upper()}",
        )
        candle_interval = INTERVAL_MAP.get(interval_min, GrowwAPI.CANDLE_INTERVAL_MIN_5)
        start_str = start_dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
        end_str = end_dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")

        try:
            resp = _retry_with_backoff(
                lambda: client.get_historical_candles(
                    exchange=resolved_exchange,
                    segment=GrowwAPI.SEGMENT_CASH,
                    groww_symbol=groww_symbol,
                    start_time=start_str,
                    end_time=end_str,
                    candle_interval=candle_interval,
                    timeout=15,
                ),
                sleep_fn=self._sleep_fn,
            )
        except Exception as exc:
            if "forbidden" in str(exc).lower():
                raise MarketDataAccessError(
                    "Groww historical candles returned Access Forbidden. "
                    "Verify your Groww Market Data API subscription is active."
                ) from exc
            raise

        raw_candles = resp.get("candles", []) if isinstance(resp, dict) else []
        parsed: list[dict[str, Any]] = []
        for row in raw_candles:
            if isinstance(row, (list, tuple)) and len(row) >= 5:
                ts_raw = row[0]
                if isinstance(ts_raw, (int, float)):
                    ts_sec = ts_raw / 1000.0 if ts_raw > 1e12 else float(ts_raw)
                    ts = datetime.fromtimestamp(ts_sec, tz=IST)
                else:
                    ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                    ts = ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)
                parsed.append(
                    {
                        "timestamp": ts,
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]) if len(row) > 5 and row[5] is not None else 0.0,
                    }
                )
        return sorted(parsed, key=lambda c: c["timestamp"])

    def get_ltp(self, *, exchange_trading_symbol: str, segment: str) -> float:
        client = self._require_client()
        try:
            resp = _retry_with_backoff(
                lambda: client.get_ltp(
                    exchange_trading_symbols=(exchange_trading_symbol,),
                    segment=segment,
                    timeout=10,
                ),
                sleep_fn=self._sleep_fn,
            )
        except Exception as exc:
            if "forbidden" in str(exc).lower():
                raise MarketDataAccessError(
                    f"Groww LTP for {exchange_trading_symbol} returned Access Forbidden. "
                    "Verify your Groww Market Data API subscription is active."
                ) from exc
            raise

        if isinstance(resp, dict):
            val = resp.get(exchange_trading_symbol)
            if isinstance(val, dict) and "ltp" in val:
                return float(val["ltp"])
            if val is not None:
                return float(val)
        raise MarketDataAccessError(f"Unexpected Groww LTP response for {exchange_trading_symbol}")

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
    ) -> dict[str, Any]:
        """Submit an option order, strictly blocked in paper mode (ENABLE_LIVE_ORDERS=false)."""
        tx = transaction_type.upper()
        if tx not in (GrowwAPI.TRANSACTION_TYPE_BUY, GrowwAPI.TRANSACTION_TYPE_SELL):
            raise ValueError(f"Invalid transaction_type: {transaction_type}")
        ref_id = f"ORB{uuid.uuid4().hex[:8].upper()}"
        resolved_product = (product or self._settings.orb_product).upper()

        tick = contract.tick_size if contract.tick_size > 0 else 0.05
        if order_type in (GrowwAPI.ORDER_TYPE_LIMIT, GrowwAPI.ORDER_TYPE_STOP_LOSS):
            resolved_price = round_to_tick(
                price if price is not None else reference_price,
                tick,
            )
        else:
            resolved_price = 0.0
        resolved_trigger = (
            round_to_tick(trigger_price, tick) if trigger_price is not None else None
        )

        if not is_live_orders_enabled(self._settings):
            order_id = f"PAPER-{ref_id}"
            logger.info(
                "[PAPER] Simulated %s %s %s x%d @ %.2f "
                "(price=%.2f, product=%s, trigger=%s, reason=%s) -> %s",
                tx,
                order_type,
                contract.trading_symbol,
                quantity,
                reference_price,
                resolved_price,
                resolved_product,
                resolved_trigger,
                reason,
                order_id,
            )
            is_fill = order_type in (GrowwAPI.ORDER_TYPE_MARKET, GrowwAPI.ORDER_TYPE_LIMIT)
            status = "PAPER_FILLED" if is_fill else "PAPER_OPEN"
            return {
                "order_id": order_id,
                "order_reference_id": ref_id,
                "status": status,
                "filled_price": round(float(reference_price), 2),
                "paper": True,
            }

        client = self._require_client()
        logger.warning(
            "[LIVE ORDER] Submitting %s %s %s x%d (price=%.2f, product=%s, trigger=%s, reason=%s)",
            tx,
            order_type,
            contract.trading_symbol,
            quantity,
            resolved_price,
            resolved_product,
            resolved_trigger,
            reason,
        )
        # Never blindly retry place_order on network timeouts to avoid duplicate live fills.
        resp = client.place_order(
            validity=GrowwAPI.VALIDITY_DAY,
            exchange=contract.exchange,
            order_type=order_type,
            product=resolved_product,
            quantity=int(quantity),
            segment=contract.segment,
            trading_symbol=contract.trading_symbol,
            transaction_type=tx,
            order_reference_id=ref_id,
            price=resolved_price,
            trigger_price=resolved_trigger,
            timeout=15,
        )
        order_id = str(resp.get("groww_order_id") or resp.get("order_id") or ref_id)
        order_status = str(resp.get("order_status", "SUBMITTED")).upper()
        filled_price = round(float(reference_price), 2)

        if order_status in ("REJECTED", "CANCELLED", "FAILED"):
            remark = str(resp.get("remark") or resp.get("rejection_reason") or order_status)
            raise OrderRejectedError(
                f"Groww {order_status} order {order_id} ({contract.trading_symbol}): {remark}"
            )

        if verify_fill and hasattr(client, "get_order_status"):
            for attempt in range(3):
                try:
                    st = client.get_order_status(
                        segment=contract.segment,
                        groww_order_id=order_id,
                        timeout=10,
                    )
                except Exception as exc:
                    logger.warning("Order status poll failed for %s: %s", order_id, exc)
                    break
                polled_status = str(st.get("order_status") or st.get("status") or "").upper()
                if polled_status:
                    order_status = polled_status
                if order_status in ("REJECTED", "CANCELLED", "FAILED"):
                    remark = str(st.get("remark") or st.get("rejection_reason") or order_status)
                    raise OrderRejectedError(
                        f"Groww {order_status} order {order_id} "
                        f"({contract.trading_symbol}): {remark}"
                    )
                avg_px = st.get("average_fill_price") or st.get("filled_price")
                if avg_px and float(avg_px) > 0:
                    filled_price = round(float(avg_px), 2)
                if order_status in ("EXECUTED", "COMPLETE", "COMPLETED", "FILLED"):
                    break
                if attempt < 2:
                    self._sleep_fn(0.35)

        return {
            "order_id": order_id,
            "order_reference_id": ref_id,
            "status": order_status,
            "filled_price": filled_price,
            "paper": False,
        }

    def modify_option_order(
        self,
        *,
        order_id: str,
        quantity: int,
        order_type: str = GrowwAPI.ORDER_TYPE_STOP_LOSS,
        price: float | None = None,
        trigger_price: float | None = None,
        segment: str = GrowwAPI.SEGMENT_FNO,
        tick_size: float = 0.05,
    ) -> dict[str, Any]:
        """Modify a resting protective SL order (e.g., move to breakeven on 1:1 TSL)."""
        resolved_price = round_to_tick(price, tick_size) if price is not None else None
        resolved_trigger = (
            round_to_tick(trigger_price, tick_size) if trigger_price is not None else None
        )
        if not is_live_orders_enabled(self._settings) or order_id.startswith("PAPER-"):
            logger.info(
                "[PAPER] Modified protective order %s -> trigger=%s, price=%s",
                order_id,
                resolved_trigger,
                resolved_price,
            )
            return {
                "order_id": order_id,
                "status": "PAPER_MODIFIED",
                "trigger_price": resolved_trigger,
                "price": resolved_price,
                "paper": True,
            }
        client = self._require_client()
        return _retry_with_backoff(
            lambda: client.modify_order(
                order_type=order_type,
                segment=segment,
                groww_order_id=order_id,
                quantity=int(quantity),
                price=resolved_price,
                trigger_price=resolved_trigger,
                timeout=15,
            ),
            sleep_fn=self._sleep_fn,
        )

    def get_order_status(
        self, *, order_id: str, segment: str = GrowwAPI.SEGMENT_FNO
    ) -> dict[str, Any]:
        if not is_live_orders_enabled(self._settings) or order_id.startswith("PAPER-"):
            return {"order_id": order_id, "order_status": "PAPER_OPEN", "paper": True}
        client = self._require_client()
        return _retry_with_backoff(
            lambda: client.get_order_status(
                segment=segment,
                groww_order_id=order_id,
                timeout=10,
            ),
            sleep_fn=self._sleep_fn,
        )

    def cancel_option_order(
        self, *, order_id: str, segment: str = GrowwAPI.SEGMENT_FNO
    ) -> dict[str, Any]:
        if not is_live_orders_enabled(self._settings) or order_id.startswith("PAPER-"):
            logger.info("[PAPER] Cancelled protective order %s", order_id)
            return {"order_id": order_id, "status": "PAPER_CANCELLED", "paper": True}
        client = self._require_client()
        return _retry_with_backoff(
            lambda: client.cancel_order(groww_order_id=order_id, segment=segment, timeout=15),
            sleep_fn=self._sleep_fn,
        )
