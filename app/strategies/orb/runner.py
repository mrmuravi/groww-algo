"""ORB strategy runner, isolated per-strategy state store, CSV logger, and offline simulator."""

from __future__ import annotations

import csv
import json
import logging
import os
import tempfile
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from growwapi import GrowwAPI

from app.brokers.groww_client import OptionContract, round_to_tick
from app.core.config import Settings
from app.core.runtime import is_live_orders_enabled
from app.strategies.base import (
    IST,
    OptionsBrokerAdapter,
    StrategyInstanceConfig,
    now_ist,
)
from app.strategies.orb.config import ORBConfig
from app.strategies.orb.engine import (
    Candle,
    OptionPosition,
    ORBState,
    build_option_risk_levels,
    calculate_option_pnl,
    compute_opening_range,
    evaluate_entry,
    evaluate_exit,
    orb_end_time,
)

logger = logging.getLogger(__name__)

CSV_COLUMNS = [
    "timestamp_ist",
    "strategy_id",
    "mode",
    "event",
    "underlying",
    "option_symbol",
    "option_type",
    "strike",
    "quantity",
    "spot_price",
    "option_price",
    "option_sl",
    "option_target",
    "orb_high",
    "orb_low",
    "order_id",
    "sl_order_id",
    "pnl",
    "trades_today",
    "reason",
]

DEFAULT_MOCK_LOT_SIZES: dict[str, int] = {
    "NIFTY": 65,
    "BANKNIFTY": 30,
    "FINNIFTY": 65,
    "MIDCPNIFTY": 120,
    "SENSEX": 20,
}

DEFAULT_STRIKE_STEPS: dict[str, float] = {
    "NIFTY": 50.0,
    "BANKNIFTY": 100.0,
    "FINNIFTY": 50.0,
    "MIDCPNIFTY": 25.0,
    "SENSEX": 100.0,
}


class ORBStateStore:
    """Atomic JSON state store isolated per strategy_id."""

    def __init__(self, state_file: Path) -> None:
        self.state_file = Path(state_file)

    def load(self, *, strategy_id: str, trading_date: str, underlying: str) -> ORBState:
        if not self.state_file.exists():
            return ORBState(
                strategy_id=strategy_id,
                trading_date=trading_date,
                underlying=underlying,
                updated_at=now_ist().isoformat(),
            )
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            loaded = ORBState.from_dict(raw)
        except Exception as exc:
            logger.error("Corrupt state file %s (%s); starting fresh.", self.state_file, exc)
            return ORBState(
                strategy_id=strategy_id,
                trading_date=trading_date,
                underlying=underlying,
                updated_at=now_ist().isoformat(),
            )

        if (
            loaded.trading_date != trading_date
            or loaded.underlying != underlying
            or loaded.strategy_id != strategy_id
        ):
            return ORBState(
                strategy_id=strategy_id,
                trading_date=trading_date,
                underlying=underlying,
                updated_at=now_ist().isoformat(),
            )
        return loaded

    def save(self, state: ORBState) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        state.updated_at = now_ist().isoformat()
        tmp = self.state_file.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state.to_dict(), indent=2))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_file)


class ORBTradeCSVLogger:
    """Appends per-strategy trade and ORB events to data/<strategy_id>_trades_YYYY-MM-DD.csv."""

    def __init__(self, data_dir: Path, strategy_id: str) -> None:
        self.data_dir = Path(data_dir)
        self.strategy_id = strategy_id
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def csv_path(self, trading_date: str) -> Path:
        return self.data_dir / f"{self.strategy_id}_trades_{trading_date}.csv"

    def log(
        self,
        *,
        ts: datetime,
        paper: bool,
        event: str,
        underlying: str,
        option_symbol: str = "",
        option_type: str = "",
        strike: float | str = "",
        quantity: int = 0,
        spot_price: float | str = "",
        option_price: float | str = "",
        option_sl: float | str = "",
        option_target: float | str = "",
        orb_high: float | str = "",
        orb_low: float | str = "",
        order_id: str = "",
        sl_order_id: str = "",
        pnl: float | str = "",
        trades_today: int = 0,
        reason: str = "",
    ) -> Path:
        local = ts.astimezone(IST)
        path = self.csv_path(local.strftime("%Y-%m-%d"))
        exists = path.exists() and path.stat().st_size > 0
        row = {
            "timestamp_ist": local.strftime("%Y-%m-%d %H:%M:%S IST"),
            "strategy_id": self.strategy_id,
            "mode": "PAPER" if paper else "LIVE",
            "event": event,
            "underlying": underlying,
            "option_symbol": option_symbol,
            "option_type": option_type,
            "strike": strike,
            "quantity": quantity,
            "spot_price": spot_price,
            "option_price": option_price,
            "option_sl": option_sl,
            "option_target": option_target,
            "orb_high": orb_high,
            "orb_low": orb_low,
            "order_id": order_id,
            "sl_order_id": sl_order_id,
            "pnl": pnl,
            "trades_today": trades_today,
            "reason": reason,
        }
        with open(path, "a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            if not exists:
                writer.writeheader()
            writer.writerow(row)
        return path


class ORBStrategyRunner:
    """Runs a single configured Index Options ORB strategy instance."""

    def __init__(
        self,
        *,
        instance_config: StrategyInstanceConfig,
        settings: Settings,
        broker: OptionsBrokerAdapter | None = None,
        data_dir: Path | None = None,
        clock: Callable[[], datetime] = now_ist,
    ) -> None:
        self.instance_config = instance_config
        self.strategy_id = instance_config.id
        self.settings = settings
        self.cfg = ORBConfig.from_instance(instance_config, settings)
        self.broker = broker
        self.clock = clock

        resolved_data_dir = Path(data_dir) if data_dir is not None else settings.data_path
        self.state_store = ORBStateStore(resolved_data_dir / f"{self.strategy_id}_state.json")
        self.csv_logger = ORBTradeCSVLogger(resolved_data_dir, self.strategy_id)

        today = self.clock().astimezone(IST).strftime("%Y-%m-%d")
        self.state = self.state_store.load(
            strategy_id=self.strategy_id,
            trading_date=today,
            underlying=self.cfg.index,
        )
        self.state_store.save(self.state)

    def _require_broker(self) -> OptionsBrokerAdapter:
        if self.broker is None:
            raise RuntimeError(f"Strategy '{self.strategy_id}' has no broker attached.")
        return self.broker

    def _spot_exchange_symbol(self) -> str:
        return f"{self.cfg.exchange}_{self.cfg.index}"

    def _ensure_today(self, current_dt: datetime) -> None:
        today = current_dt.astimezone(IST).strftime("%Y-%m-%d")
        if self.state.trading_date != today:
            self.state = self.state_store.load(
                strategy_id=self.strategy_id,
                trading_date=today,
                underlying=self.cfg.index,
            )
            self.state_store.save(self.state)

    def get_state_dict(self) -> dict[str, Any]:
        today = self.clock().astimezone(IST).strftime("%Y-%m-%d")
        state = self.state_store.load(
            strategy_id=self.strategy_id,
            trading_date=today,
            underlying=self.cfg.index,
        )
        return state.to_dict()

    def _exit_open_position(
        self,
        *,
        current_dt: datetime,
        spot_ltp: float,
        option_ltp: float,
        reason: str,
    ) -> None:
        pos = self.state.open_position
        if pos is None:
            return
        broker = self._require_broker()
        contract = OptionContract(
            trading_symbol=pos.trading_symbol,
            groww_symbol=pos.groww_symbol,
            exchange=self.cfg.exchange,
            segment=GrowwAPI.SEGMENT_FNO,
            underlying_symbol=self.cfg.index,
            expiry_date=pos.expiry_date,
            strike_price=pos.strike_price,
            option_type=pos.option_type,
            lot_size=pos.quantity,
        )

        self.state.order_pending = True
        self.state_store.save(self.state)
        sl_already_filled = False
        exit_order: dict[str, Any] = {
            "order_id": pos.sl_order_id or "SL-FILLED",
            "filled_price": option_ltp,
        }
        try:
            if pos.sl_order_id:
                get_status = getattr(broker, "get_order_status", None)
                if callable(get_status):
                    try:
                        st = get_status(
                            order_id=pos.sl_order_id,
                            segment=GrowwAPI.SEGMENT_FNO,
                        )
                        order_status = str(
                            st.get("order_status") or st.get("status") or ""
                        ).upper()
                        if order_status in ("EXECUTED", "COMPLETE", "COMPLETED", "FILLED"):
                            sl_already_filled = True
                            avg_px = st.get("average_fill_price") or st.get("price")
                            if avg_px:
                                exit_order["filled_price"] = float(avg_px)
                    except Exception as exc:
                        logger.warning(
                            "Could not check protective SL status for %s (%s); attempting cancel.",
                            pos.sl_order_id,
                            exc,
                        )
                if not sl_already_filled:
                    try:
                        broker.cancel_option_order(
                            order_id=pos.sl_order_id,
                            segment=GrowwAPI.SEGMENT_FNO,
                        )
                    except Exception as exc:
                        logger.warning(
                            "Protective SL cancel failed for %s (%s); continuing with exit.",
                            pos.sl_order_id,
                            exc,
                        )
            if not sl_already_filled:
                exit_order = broker.place_option_order(
                    contract=contract,
                    transaction_type=GrowwAPI.TRANSACTION_TYPE_SELL,
                    quantity=pos.quantity,
                    reference_price=option_ltp,
                    order_type=GrowwAPI.ORDER_TYPE_MARKET,
                    product=self.cfg.product,
                    reason=reason,
                    verify_fill=True,
                )
        finally:
            self.state.order_pending = False

        fill_premium = float(exit_order.get("filled_price", option_ltp))
        pnl = calculate_option_pnl(pos, fill_premium)
        self.state.realized_pnl = round(self.state.realized_pnl + pnl, 2)
        if self.state.realized_pnl <= self.cfg.daily_max_loss:
            self.state.circuit_breaker_hit = True

        self.state.trade_history.append(
            {
                "strategy_id": self.strategy_id,
                "direction": pos.direction,
                "option_type": pos.option_type,
                "trading_symbol": pos.trading_symbol,
                "strike_price": pos.strike_price,
                "quantity": pos.quantity,
                "entry_spot": pos.entry_spot,
                "exit_spot": round(spot_ltp, 2),
                "entry_premium": pos.entry_premium,
                "exit_premium": fill_premium,
                "pnl": pnl,
                "trailing_sl_active": pos.trailing_sl_active,
                "entry_time": pos.entry_time,
                "exit_time": current_dt.astimezone(IST).isoformat(),
                "exit_reason": reason,
                "entry_order_id": pos.entry_order_id,
                "exit_order_id": exit_order["order_id"],
                "paper": pos.paper,
            }
        )
        self.state.open_position = None
        if reason.startswith("HARD_SQUARE_OFF"):
            self.state.squared_off_today = True
        self.state_store.save(self.state)

        orb_high = self.state.opening_range.high if self.state.opening_range else ""
        orb_low = self.state.opening_range.low if self.state.opening_range else ""
        self.csv_logger.log(
            ts=current_dt,
            paper=not is_live_orders_enabled(self.settings),
            event="EXIT",
            underlying=self.cfg.index,
            option_symbol=pos.trading_symbol,
            option_type=pos.option_type,
            strike=pos.strike_price,
            quantity=pos.quantity,
            spot_price=round(spot_ltp, 2),
            option_price=fill_premium,
            option_sl=pos.option_sl,
            option_target=pos.option_target,
            orb_high=orb_high,
            orb_low=orb_low,
            order_id=str(exit_order["order_id"]),
            sl_order_id=pos.sl_order_id or "",
            pnl=pnl,
            trades_today=self.state.trades_today,
            reason=reason,
        )

    def run_tick(self) -> str:
        """Run one deterministic evaluation cycle for this strategy instance."""
        broker = self._require_broker()
        current_dt = self.clock().astimezone(IST)
        self._ensure_today(current_dt)

        if self.state.open_position is not None:
            pos = self.state.open_position
            spot_ltp = broker.get_ltp(
                exchange_trading_symbol=self._spot_exchange_symbol(),
                segment=GrowwAPI.SEGMENT_CASH,
            )
            option_ltp = broker.get_ltp(
                exchange_trading_symbol=f"{self.cfg.exchange}_{pos.trading_symbol}",
                segment=GrowwAPI.SEGMENT_FNO,
            )
            exit_sig = evaluate_exit(
                pos,
                spot_ltp=spot_ltp,
                option_ltp=option_ltp,
                now_ist=current_dt,
                cfg=self.cfg,
                realized_pnl=self.state.realized_pnl,
            )
            if exit_sig.trailing_sl_activated:
                pos.trailing_sl_active = True
                if exit_sig.updated_option_sl is not None:
                    pos.option_sl = exit_sig.updated_option_sl
                if exit_sig.updated_spot_sl is not None:
                    pos.spot_sl = exit_sig.updated_spot_sl
                self.state_store.save(self.state)
                if pos.sl_order_id and not exit_sig.should_exit:
                    modify_fn = getattr(broker, "modify_option_order", None)
                    if callable(modify_fn):
                        be_trigger = round_to_tick(pos.option_sl, 0.05)
                        be_limit = round_to_tick(max(0.05, be_trigger * 0.98), 0.05)
                        try:
                            modify_fn(
                                order_id=pos.sl_order_id,
                                quantity=pos.quantity,
                                order_type=GrowwAPI.ORDER_TYPE_STOP_LOSS,
                                price=be_limit,
                                trigger_price=be_trigger,
                                segment=GrowwAPI.SEGMENT_FNO,
                                tick_size=0.05,
                            )
                        except Exception as exc:
                            logger.warning(
                                "Could not move broker SL order %s to breakeven (%s); "
                                "software TSL remains active.",
                                pos.sl_order_id,
                                exc,
                            )
                self.csv_logger.log(
                    ts=current_dt,
                    paper=pos.paper,
                    event="TSL_BREAKEVEN",
                    underlying=self.cfg.index,
                    option_symbol=pos.trading_symbol,
                    option_type=pos.option_type,
                    strike=pos.strike_price,
                    quantity=pos.quantity,
                    spot_price=round(spot_ltp, 2),
                    option_price=round(option_ltp, 2),
                    option_sl=pos.option_sl,
                    option_target=pos.option_target,
                    trades_today=self.state.trades_today,
                    reason="MOVED_SL_TO_COST_AT_1TO1",
                )
            if exit_sig.should_exit:
                self._exit_open_position(
                    current_dt=current_dt,
                    spot_ltp=spot_ltp,
                    option_ltp=option_ltp,
                    reason=exit_sig.reason,
                )
                return f"EXITED:{exit_sig.reason}"
            return f"HOLD_POSITION:{pos.trading_symbol}@OPT={option_ltp:.2f},SPOT={spot_ltp:.2f}"

        if current_dt.time() < orb_end_time(self.cfg.window_minutes):
            return "WAITING_FOR_ORB_WINDOW"

        sq_h, sq_m = (int(p) for p in self.cfg.square_off_time.split(":")[:2])
        if (current_dt.hour, current_dt.minute) >= (sq_h, sq_m):
            if not self.state.squared_off_today:
                self.state.squared_off_today = True
                self.state_store.save(self.state)
            return "FLAT_AFTER_SQUARE_OFF"

        day_start = current_dt.replace(hour=9, minute=15, second=0, microsecond=0)
        raw_candles = broker.get_spot_candles(
            underlying=self.cfg.index,
            start_dt=day_start,
            end_dt=current_dt,
            interval_min=self.cfg.candle_interval_min,
            exchange=self.cfg.exchange,
        )
        candles = [Candle.from_dict(c) for c in raw_candles]

        if self.state.opening_range is None:
            orb = compute_opening_range(
                candles,
                trading_date=current_dt.date(),
                cfg=self.cfg,
                now_ist=current_dt,
            )
            if orb is None:
                return "ORB_NOT_READY"
            self.state.opening_range = orb
            self.state_store.save(self.state)
            self.csv_logger.log(
                ts=current_dt,
                paper=not is_live_orders_enabled(self.settings),
                event="ORB_FILTERED" if orb.filtered_out else "ORB_LOCKED",
                underlying=self.cfg.index,
                orb_high=orb.high,
                orb_low=orb.low,
                trades_today=self.state.trades_today,
                reason=orb.filter_reason or f"WIDTH={orb.width:.2f}({orb.width_pct:.2f}%)",
            )

        spot_ltp = broker.get_ltp(
            exchange_trading_symbol=self._spot_exchange_symbol(),
            segment=GrowwAPI.SEGMENT_CASH,
        )
        entry_sig = evaluate_entry(
            candles,
            spot_ltp=spot_ltp,
            opening_range=self.state.opening_range,
            state=self.state,
            cfg=self.cfg,
            now_ist=current_dt,
        )

        if entry_sig.candle_ts:
            self.state.last_evaluated_candle_ts = entry_sig.candle_ts
            self.state_store.save(self.state)

        if entry_sig.action not in ("BUY_CE", "BUY_PE"):
            if (
                entry_sig.reason == "DAILY_MAX_LOSS_CIRCUIT_BREAKER"
                and not self.state.circuit_breaker_hit
            ):
                self.state.circuit_breaker_hit = True
                self.state_store.save(self.state)
            return f"HOLD:{entry_sig.reason}"

        option_type = "CE" if entry_sig.action == "BUY_CE" else "PE"
        direction = "LONG" if option_type == "CE" else "SHORT"
        contract = broker.resolve_option_contract(
            underlying=self.cfg.index,
            spot_price=entry_sig.spot_price,
            option_type=option_type,
            as_of_date=current_dt.date(),
            strike_offset=self.cfg.strike_offset,
            exchange=self.cfg.exchange,
        )
        option_ltp = broker.get_ltp(
            exchange_trading_symbol=contract.exchange_trading_symbol,
            segment=GrowwAPI.SEGMENT_FNO,
        )
        quantity = self.instance_config.resolve_quantity(contract.lot_size)

        self.state.order_pending = True
        self.state_store.save(self.state)
        sl_order_id: str | None = None
        tick = contract.tick_size if contract.tick_size > 0 else 0.05
        if self.cfg.slippage_cap_pct > 0:
            entry_order_type = GrowwAPI.ORDER_TYPE_LIMIT
            entry_limit_price: float | None = round_to_tick(
                option_ltp * (1.0 + self.cfg.slippage_cap_pct),
                tick,
            )
        else:
            entry_order_type = GrowwAPI.ORDER_TYPE_MARKET
            entry_limit_price = None

        try:
            entry_order = broker.place_option_order(
                contract=contract,
                transaction_type=GrowwAPI.TRANSACTION_TYPE_BUY,
                quantity=quantity,
                reference_price=option_ltp,
                order_type=entry_order_type,
                price=entry_limit_price,
                product=self.cfg.product,
                reason=entry_sig.reason,
                verify_fill=True,
            )
            fill_premium = float(entry_order.get("filled_price", option_ltp))
            opt_sl, opt_be, opt_tp = build_option_risk_levels(
                entry_premium=fill_premium,
                cfg=self.cfg,
            )

            # Persist the open position immediately after entry fills so a failed
            # protective SL order can NEVER leave an untracked live position.
            self.state.open_position = OptionPosition(
                direction=direction,
                option_type=option_type,
                trading_symbol=contract.trading_symbol,
                groww_symbol=contract.groww_symbol,
                expiry_date=contract.expiry_date,
                strike_price=contract.strike_price,
                quantity=quantity,
                entry_spot=entry_sig.spot_price,
                spot_sl=entry_sig.spot_sl,
                spot_breakeven_trigger=entry_sig.spot_breakeven_trigger,
                spot_target=entry_sig.spot_target,
                entry_premium=fill_premium,
                option_sl=opt_sl,
                option_breakeven_trigger=opt_be,
                option_target=opt_tp,
                trailing_sl_active=False,
                entry_time=current_dt.isoformat(),
                entry_order_id=str(entry_order["order_id"]),
                sl_order_id=None,
                paper=not is_live_orders_enabled(self.settings),
            )
            self.state.trades_today += 1
            if direction == "LONG":
                self.state.long_trades_today += 1
            else:
                self.state.short_trades_today += 1
            self.state_store.save(self.state)

            # Exchanges disallow SL-M on index options; place tick-rounded SL-Limit
            # with a 2% marketable limit buffer below trigger_price.
            tick = contract.tick_size if contract.tick_size > 0 else 0.05
            sl_trigger = round_to_tick(opt_sl, tick)
            sl_limit = round_to_tick(max(tick, sl_trigger * 0.98), tick)
            try:
                sl_order = broker.place_option_order(
                    contract=contract,
                    transaction_type=GrowwAPI.TRANSACTION_TYPE_SELL,
                    quantity=quantity,
                    reference_price=sl_trigger,
                    order_type=GrowwAPI.ORDER_TYPE_STOP_LOSS,
                    price=sl_limit,
                    trigger_price=sl_trigger,
                    product=self.cfg.product,
                    reason="INITIAL_OPTION_SL_LIMIT",
                )
                sl_order_id = str(sl_order["order_id"])
                self.state.open_position.sl_order_id = sl_order_id
            except Exception as exc:
                logger.error(
                    "Protective SL-Limit order failed for %s (%s); bot software SL remains active.",
                    contract.trading_symbol,
                    exc,
                )
        finally:
            self.state.order_pending = False
            self.state_store.save(self.state)

        self.csv_logger.log(
            ts=current_dt,
            paper=not is_live_orders_enabled(self.settings),
            event="ENTRY",
            underlying=self.cfg.index,
            option_symbol=contract.trading_symbol,
            option_type=option_type,
            strike=contract.strike_price,
            quantity=quantity,
            spot_price=entry_sig.spot_price,
            option_price=fill_premium,
            option_sl=opt_sl,
            option_target=opt_tp,
            orb_high=self.state.opening_range.high if self.state.opening_range else "",
            orb_low=self.state.opening_range.low if self.state.opening_range else "",
            order_id=str(entry_order["order_id"]),
            sl_order_id=sl_order_id or "",
            trades_today=self.state.trades_today,
            reason=entry_sig.reason,
        )
        return f"ENTERED:{entry_sig.action}:{contract.trading_symbol}"

    def simulate(self) -> dict[str, Any]:
        return run_orb_simulation(self.instance_config, self.settings)


class MockOptionsBroker:
    """Offline synthetic Index Spot + ATM/ITM Option simulator for any supported index."""

    def __init__(
        self,
        *,
        underlying: str,
        spot_candles: list[dict[str, Any]],
        lot_size: int | None = None,
        expiry_date: str = "2026-12-22",
    ) -> None:
        self.underlying = underlying.upper()
        self.spot_candles = spot_candles
        self.lot_size = lot_size or DEFAULT_MOCK_LOT_SIZES.get(self.underlying, 50)
        self.expiry_date = expiry_date
        self.current_time: datetime = spot_candles[0]["timestamp"]
        self.orders: list[dict[str, Any]] = []
        self.cancelled_orders: list[str] = []
        self._option_base_spot: dict[str, tuple[str, float]] = {}

    def set_clock(self, ts: datetime) -> None:
        self.current_time = ts.astimezone(IST)

    def _current_spot(self) -> float:
        visible = [c for c in self.spot_candles if c["timestamp"] <= self.current_time]
        return float(visible[-1]["close"]) if visible else float(self.spot_candles[0]["close"])

    def get_spot_candles(
        self,
        *,
        underlying: str,
        start_dt: datetime,
        end_dt: datetime,
        interval_min: int = 5,
        exchange: str | None = None,
    ) -> list[dict[str, Any]]:
        del underlying, start_dt, interval_min, exchange
        cutoff = min(end_dt.astimezone(IST), self.current_time)
        return [c for c in self.spot_candles if c["timestamp"] <= cutoff]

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
        del as_of_date
        idx = underlying.upper()
        step = DEFAULT_STRIKE_STEPS.get(idx, 50.0)
        atm = round(spot_price / step) * step
        delta_strike = strike_offset * step
        strike = atm - delta_strike if option_type == "CE" else atm + delta_strike
        exch = (exchange or "NSE").upper()
        sym = f"{idx}26D22{int(strike)}{option_type}"
        self._option_base_spot.setdefault(sym, (option_type, spot_price))
        return OptionContract(
            trading_symbol=sym,
            groww_symbol=f"{exch}-{idx}-22Dec26-{int(strike)}-{option_type}",
            exchange=exch,
            segment=GrowwAPI.SEGMENT_FNO,
            underlying_symbol=idx,
            expiry_date=self.expiry_date,
            strike_price=strike,
            option_type=option_type,
            lot_size=self.lot_size,
        )

    def get_ltp(self, *, exchange_trading_symbol: str, segment: str) -> float:
        spot = self._current_spot()
        if segment == GrowwAPI.SEGMENT_CASH:
            return round(spot, 2)
        sym = exchange_trading_symbol.split("_", 1)[-1]
        opt_type, entry_spot = self._option_base_spot.get(sym, ("CE", spot))
        delta = 0.55 if opt_type == "CE" else -0.55
        premium = max(5.0, 150.0 + (spot - entry_spot) * delta)
        return round(premium, 2)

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
        del verify_fill
        order_id = f"PAPER-SIM-{len(self.orders) + 1:04d}"
        rec = {
            "order_id": order_id,
            "trading_symbol": contract.trading_symbol,
            "transaction_type": transaction_type,
            "order_type": order_type,
            "product": product or "MIS",
            "quantity": quantity,
            "price": price,
            "filled_price": round(float(reference_price), 2),
            "trigger_price": trigger_price,
            "reason": reason,
            "timestamp_ist": self.current_time.isoformat(),
            "paper": True,
        }
        self.orders.append(rec)
        return rec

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
        del quantity, order_type, segment, tick_size
        return {
            "order_id": order_id,
            "status": "PAPER_MODIFIED",
            "price": price,
            "trigger_price": trigger_price,
            "paper": True,
        }

    def cancel_option_order(
        self, *, order_id: str, segment: str = GrowwAPI.SEGMENT_FNO
    ) -> dict[str, Any]:
        del segment
        self.cancelled_orders.append(order_id)
        return {"order_id": order_id, "status": "PAPER_CANCELLED", "paper": True}


def build_synthetic_index_day(trading_day: date, index: str = "NIFTY") -> list[dict[str, Any]]:
    """Build deterministic 5-min Spot Index candles scaled to the target index."""
    base_map = {
        "NIFTY": 24000.0,
        "BANKNIFTY": 52000.0,
        "FINNIFTY": 23500.0,
        "MIDCPNIFTY": 12500.0,
        "SENSEX": 79000.0,
    }
    base = base_map.get(index.upper(), 24000.0)
    scale = base / 24000.0
    start = datetime(trading_day.year, trading_day.month, trading_day.day, 9, 15, tzinfo=IST)

    # Offsets relative to 24000 base -> ORB [base+20, base+120] (~0.42% width)
    bars = [
        (0, 60, 105, 30, 80, 1000),
        (5, 80, 120, 45, 90, 1100),
        (10, 90, 110, 20, 75, 900),
        (15, 80, 155, 75, 145, 1800),
        (20, 145, 215, 140, 210, 1500),
        (25, 210, 285, 200, 275, 1600),
        (30, 275, 360, 270, 350, 1700),
        (45, 250, 260, 100, 120, 1300),
        (55, 120, 130, 10, 25, 1400),
        (60, 25, 35, -20, -10, 1900),
        (350, -10, 15, -35, -20, 1100),
        (360, -20, -5, -45, -30, 1000),
        (365, -30, -15, -40, -25, 900),
    ]
    return [
        {
            "timestamp": start + timedelta(minutes=offset),
            "open": round(base + open_ * scale, 2),
            "high": round(base + high * scale, 2),
            "low": round(base + low * scale, 2),
            "close": round(base + close * scale, 2),
            "volume": float(vol),
        }
        for offset, open_, high, low, close, vol in bars
    ]


def run_orb_simulation(
    instance_config: StrategyInstanceConfig,
    settings: Settings,
) -> dict[str, Any]:
    """Run an isolated offline full-day paper simulation for one ORB strategy instance."""
    sim_dir = Path(tempfile.mkdtemp(prefix=f"groww_{instance_config.id}_sim_"))
    sim_settings = settings.model_copy(
        update={"enable_live_orders": False, "data_dir": str(sim_dir)}
    )
    sim_day = now_ist().date()
    candles = build_synthetic_index_day(sim_day, index=instance_config.index)
    broker = MockOptionsBroker(underlying=instance_config.index, spot_candles=candles)

    clock_ref = [candles[0]["timestamp"]]
    runner = ORBStrategyRunner(
        instance_config=instance_config,
        settings=sim_settings,
        broker=broker,
        data_dir=sim_dir,
        clock=lambda: clock_ref[0],
    )

    events: list[dict[str, str]] = []
    recovered_once = False
    bar_interval = timedelta(minutes=runner.cfg.candle_interval_min)
    for bar in candles:
        # Advance clock to bar CLOSE time (bar.timestamp + interval) for completed-bar checks.
        bar_close_ts = bar["timestamp"] + bar_interval
        clock_ref[0] = bar_close_ts
        broker.set_clock(bar_close_ts)
        status = runner.run_tick()
        events.append({"time_ist": bar_close_ts.strftime("%H:%M IST"), "status": status})

        if not recovered_once and runner.state.open_position is not None:
            recovered_once = True
            runner = ORBStrategyRunner(
                instance_config=instance_config,
                settings=sim_settings,
                broker=broker,
                data_dir=sim_dir,
                clock=lambda: clock_ref[0],
            )
            assert runner.state.open_position is not None

    return {
        "mode": "PAPER_SIMULATION",
        "strategy_id": instance_config.id,
        "strategy": instance_config.strategy,
        "enabled": instance_config.enabled,
        "index": instance_config.index,
        "lots": instance_config.lots,
        "lot_size_override": instance_config.lot_size_override,
        "opening_range": runner.state.to_dict()["opening_range"],
        "trades_today": runner.state.trades_today,
        "long_trades_today": runner.state.long_trades_today,
        "short_trades_today": runner.state.short_trades_today,
        "squared_off_today": runner.state.squared_off_today,
        "realized_pnl": runner.state.realized_pnl,
        "trade_history": runner.state.trade_history,
        "orders_submitted": len(broker.orders),
        "events": events,
    }
