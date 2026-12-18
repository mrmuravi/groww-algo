"""Aggregated order, position, and daily P&L / loss-budget reporting for the Admin Portal."""

from __future__ import annotations

import csv
import logging
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from growwapi import GrowwAPI

from app.brokers.groww_client import GrowwBrokerClient
from app.core.config import Settings
from app.core.runtime import is_live_orders_enabled
from app.strategies.base import IST, now_ist
from app.strategies.orb.engine import calculate_option_pnl
from app.strategies.orb.runner import ORBStateStore
from app.strategies.registry import load_strategy_configs, resolve_strategy_params

logger = logging.getLogger(__name__)

_BROKER_CACHE_TTL_SEC = 5.0
_broker_client_singleton: GrowwBrokerClient | None = None
_broker_snapshot_cache: tuple[float, dict[str, Any]] | None = None


def _get_shared_broker(settings: Settings) -> GrowwBrokerClient:
    global _broker_client_singleton
    if _broker_client_singleton is None:
        _broker_client_singleton = GrowwBrokerClient(settings)
    _broker_client_singleton.ensure_fresh_session()
    return _broker_client_singleton


def _summarize_groww_positions(positions: list[dict[str, Any]]) -> dict[str, Any]:
    realized_total = 0.0
    unrealized_total = 0.0
    realized_available = True
    quantities_available = True
    open_unrealized_available = True
    open_positions_count = 0

    for position in positions:
        realized = position.get("realised_pnl")
        if realized is None:
            realized_available = False
        else:
            realized_total += float(realized)

        quantity = position.get("quantity")
        if quantity is None:
            quantities_available = False
            continue
        if int(quantity) == 0:
            continue

        open_positions_count += 1
        unrealized = position.get("unrealised_pnl")
        if unrealized is None:
            open_unrealized_available = False
        else:
            unrealized_total += float(unrealized)

    realized_pnl = round(realized_total, 2) if realized_available else None
    if quantities_available and open_positions_count == 0:
        unrealized_pnl: float | None = 0.0
    elif quantities_available and open_unrealized_available:
        unrealized_pnl = round(unrealized_total, 2)
    else:
        unrealized_pnl = None

    net_pnl = (
        round(realized_pnl + unrealized_pnl, 2)
        if realized_pnl is not None and unrealized_pnl is not None
        else None
    )
    return {
        "scope": "FNO",
        "position_count": len(positions),
        "open_positions_count": open_positions_count if quantities_available else None,
        "realized_pnl": realized_pnl,
        "unrealized_pnl": unrealized_pnl,
        "net_pnl": net_pnl,
        "available": net_pnl is not None,
    }


def _fetch_live_broker_snapshot(
    settings: Settings,
    open_positions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fetch sanitized Groww F&O margin, orders, and positions with short TTL caching."""
    global _broker_snapshot_cache
    now_mono = time.monotonic()
    if (
        _broker_snapshot_cache is not None
        and (now_mono - _broker_snapshot_cache[0]) < _BROKER_CACHE_TTL_SEC
    ):
        return _broker_snapshot_cache[1]

    snapshot: dict[str, Any] = {
        "connected": False,
        "fetched_at": now_ist().isoformat(),
        "error": "",
        "margin": {
            "clear_cash": 0.0,
            "option_buy_balance_available": 0.0,
            "net_fno_margin_used": 0.0,
        },
        "orders": [],
        "positions": [],
        "live_ltps": {},
    }
    try:
        broker = _get_shared_broker(settings)
        api = broker._require_client()

        margin = api.get_available_margin_details()
        if isinstance(margin, dict):
            fno = margin.get("fno_margin_details") or {}
            snapshot["margin"] = {
                "clear_cash": round(float(margin.get("clear_cash") or 0.0), 2),
                "option_buy_balance_available": round(
                    float(
                        fno.get("option_buy_balance_available")
                        or margin.get("clear_cash")
                        or 0.0
                    ),
                    2,
                ),
                "net_fno_margin_used": round(float(fno.get("net_fno_margin_used") or 0.0), 2),
            }

        raw_orders = api.get_order_list(segment=GrowwAPI.SEGMENT_FNO)
        order_items = (
            raw_orders.get("order_list", [])
            if isinstance(raw_orders, dict)
            else (raw_orders if isinstance(raw_orders, list) else [])
        )
        sanitized_orders: list[dict[str, Any]] = []
        for o in order_items:
            if not isinstance(o, dict):
                continue
            sanitized_orders.append(
                {
                    "order_id": str(o.get("groww_order_id") or o.get("order_id") or ""),
                    "order_reference_id": str(o.get("order_reference_id") or ""),
                    "trading_symbol": str(o.get("trading_symbol") or ""),
                    "exchange": str(o.get("exchange") or ""),
                    "transaction_type": str(o.get("transaction_type") or ""),
                    "order_type": str(o.get("order_type") or ""),
                    "product": str(o.get("product") or ""),
                    "quantity": int(o.get("quantity") or 0),
                    "filled_quantity": int(o.get("filled_quantity") or 0),
                    "price": float(o.get("price") or 0.0),
                    "trigger_price": float(o.get("trigger_price") or 0.0),
                    "average_fill_price": float(o.get("average_fill_price") or 0.0),
                    "order_status": str(o.get("order_status") or o.get("status") or ""),
                    "remark": str(o.get("remark") or o.get("rejection_reason") or ""),
                    "created_at": str(o.get("created_at") or o.get("order_timestamp") or ""),
                }
            )
        snapshot["orders"] = sanitized_orders

        raw_pos = api.get_positions_for_user(segment=GrowwAPI.SEGMENT_FNO)
        pos_items = (
            raw_pos.get("positions", [])
            if isinstance(raw_pos, dict)
            else (raw_pos if isinstance(raw_pos, list) else [])
        )
        sanitized_positions: list[dict[str, Any]] = []
        for p in pos_items:
            if not isinstance(p, dict):
                continue
            quantity = p.get("quantity")
            realized_pnl = p.get("realised_pnl")
            unrealized_pnl = p.get("unrealised_pnl")
            sanitized_positions.append(
                {
                    "trading_symbol": str(p.get("trading_symbol") or ""),
                    "exchange": str(p.get("exchange") or ""),
                    "product": str(p.get("product") or ""),
                    "quantity": int(quantity) if quantity is not None else None,
                    "credit_quantity": int(p.get("credit_quantity") or 0),
                    "debit_quantity": int(p.get("debit_quantity") or 0),
                    "net_price": float(p.get("net_price") or 0.0),
                    "realised_pnl": round(float(realized_pnl), 2)
                    if realized_pnl is not None
                    else None,
                    "unrealised_pnl": round(float(unrealized_pnl), 2)
                    if unrealized_pnl is not None
                    else None,
                }
            )
        snapshot["positions"] = sanitized_positions
        snapshot["pnl_summary"] = _summarize_groww_positions(sanitized_positions)

        live_ltps: dict[str, float] = {}
        for pos in open_positions:
            exch_sym = f"{pos['exchange']}_{pos['trading_symbol']}"
            try:
                live_ltps[exch_sym] = broker.get_ltp(
                    exchange_trading_symbol=exch_sym,
                    segment=GrowwAPI.SEGMENT_FNO,
                )
            except Exception:
                pass
        snapshot["live_ltps"] = live_ltps
        snapshot["connected"] = True
    except Exception as exc:
        logger.warning("Broker snapshot fetch failed: %s", exc)
        snapshot["error"] = f"{type(exc).__name__}: {exc}"

    _broker_snapshot_cache = (now_mono, snapshot)
    return snapshot


def _read_daily_csv_events(
    data_dir: Path, trading_date: str, limit: int = 60
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not data_dir.exists():
        return rows
    for path in sorted(data_dir.glob(f"*_trades_{trading_date}.csv")):
        try:
            with open(path, encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    rows.append({k: str(v or "") for k, v in row.items() if k})
        except Exception as exc:
            logger.warning("Failed reading CSV log %s: %s", path, exc)
    rows.sort(key=lambda r: r.get("timestamp_ist", ""), reverse=True)
    return rows[:limit]


def build_orders_and_pnl_summary(
    settings: Settings,
    *,
    include_broker: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build combined strategy P&L, daily loss budget, open positions, trades, and broker data."""
    current = (now or now_ist()).astimezone(IST)
    trading_date = current.strftime("%Y-%m-%d")
    data_dir = settings.data_path
    live = is_live_orders_enabled(settings)

    entries = load_strategy_configs(settings)
    strategy_summaries: list[dict[str, Any]] = []
    open_positions: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []

    total_realized_pnl = 0.0
    total_trades_today = 0
    total_daily_loss_cap = 0.0
    any_circuit_breaker = False

    for entry in entries:
        params = resolve_strategy_params(entry, settings)
        daily_max_loss = float(params.get("daily_max_loss", -2000.0))
        max_trades = int(params.get("max_trades_per_day", 2))

        store = ORBStateStore(data_dir / f"{entry.id}_state.json")
        state = store.load(
            strategy_id=entry.id,
            trading_date=trading_date,
            underlying=entry.index,
        )

        if entry.enabled:
            total_daily_loss_cap += daily_max_loss

        realized = round(float(state.realized_pnl), 2)
        total_realized_pnl = round(total_realized_pnl + realized, 2)
        total_trades_today += int(state.trades_today)
        if state.circuit_breaker_hit:
            any_circuit_breaker = True

        # Loss budget math: daily_max_loss is negative (e.g. -2500.0).
        loss_amount = max(0.0, -realized)
        cap_abs = abs(daily_max_loss)
        remaining_budget = round(max(0.0, cap_abs - loss_amount), 2) if cap_abs > 0 else 0.0
        loss_used_pct = (
            round(min(100.0, (loss_amount / cap_abs) * 100.0), 1) if cap_abs > 0 else 0.0
        )

        orb = state.opening_range
        strategy_summaries.append(
            {
                "strategy_id": entry.id,
                "index": entry.index,
                "exchange": entry.exchange,
                "enabled": entry.enabled,
                "lots": entry.lots,
                "trades_today": state.trades_today,
                "max_trades_per_day": max_trades,
                "long_trades_today": state.long_trades_today,
                "short_trades_today": state.short_trades_today,
                "realized_pnl": realized,
                "daily_max_loss": daily_max_loss,
                "remaining_loss_budget": remaining_budget,
                "loss_used_pct": loss_used_pct,
                "circuit_breaker_hit": state.circuit_breaker_hit,
                "squared_off_today": state.squared_off_today,
                "has_open_position": state.open_position is not None,
                "opening_range": asdict(orb) if orb is not None else None,
            }
        )

        if state.open_position is not None:
            pos = state.open_position
            open_positions.append(
                {
                    "strategy_id": entry.id,
                    "exchange": entry.exchange,
                    "index": entry.index,
                    "direction": pos.direction,
                    "option_type": pos.option_type,
                    "trading_symbol": pos.trading_symbol,
                    "strike_price": pos.strike_price,
                    "quantity": pos.quantity,
                    "entry_spot": pos.entry_spot,
                    "spot_sl": pos.spot_sl,
                    "entry_premium": pos.entry_premium,
                    "option_sl": pos.option_sl,
                    "option_target": pos.option_target,
                    "trailing_sl_active": pos.trailing_sl_active,
                    "entry_time": pos.entry_time,
                    "entry_order_id": pos.entry_order_id,
                    "sl_order_id": pos.sl_order_id,
                    "paper": pos.paper,
                    "current_ltp": None,
                    "unrealized_pnl": None,
                    "_pos_obj": pos,
                }
            )

        for t in state.trade_history:
            rec = dict(t)
            rec.setdefault("strategy_id", entry.id)
            trades.append(rec)

    trades.sort(key=lambda t: str(t.get("exit_time") or t.get("entry_time") or ""), reverse=True)

    broker_data: dict[str, Any] = {
        "connected": False,
        "fetched_at": "",
        "error": "",
        "margin": {
            "clear_cash": 0.0,
            "option_buy_balance_available": 0.0,
            "net_fno_margin_used": 0.0,
        },
        "orders": [],
        "positions": [],
        "pnl_summary": None,
    }
    total_unrealized_pnl = 0.0
    if include_broker:
        snap = _fetch_live_broker_snapshot(settings, open_positions)
        live_ltps = snap.get("live_ltps", {})
        for op in open_positions:
            exch_sym = f"{op['exchange']}_{op['trading_symbol']}"
            if exch_sym in live_ltps:
                ltp = float(live_ltps[exch_sym])
                upnl = calculate_option_pnl(op["_pos_obj"], ltp)
                op["current_ltp"] = round(ltp, 2)
                op["unrealized_pnl"] = upnl
                total_unrealized_pnl = round(total_unrealized_pnl + upnl, 2)
        broker_data = {k: v for k, v in snap.items() if k != "live_ltps"}

    # Strip internal position object before returning JSON
    for op in open_positions:
        op.pop("_pos_obj", None)

    total_pnl = round(total_realized_pnl + total_unrealized_pnl, 2)
    cap_abs = abs(total_daily_loss_cap)
    net_loss = max(0.0, -total_pnl)
    total_loss_used_pct = round(min(100.0, (net_loss / cap_abs) * 100.0), 1) if cap_abs > 0 else 0.0
    total_remaining_budget = round(max(0.0, cap_abs - net_loss), 2) if cap_abs > 0 else 0.0

    pnl_values = [float(t.get("pnl") or 0.0) for t in trades]
    winning_trades = sum(1 for v in pnl_values if v > 0)
    losing_trades = sum(1 for v in pnl_values if v < 0)
    gross_profit = round(sum(v for v in pnl_values if v > 0), 2)
    gross_loss = round(sum(v for v in pnl_values if v < 0), 2)

    return {
        "trading_date": trading_date,
        "timestamp_ist": current.isoformat(),
        "mode": "LIVE" if live else "PAPER",
        "enable_live_orders": live,
        "summary": {
            "total_realized_pnl": total_realized_pnl,
            "total_unrealized_pnl": total_unrealized_pnl,
            "total_pnl": total_pnl,
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "winning_trades": winning_trades,
            "losing_trades": losing_trades,
            "total_trades_today": total_trades_today,
            "open_positions_count": len(open_positions),
            "daily_loss_cap": round(total_daily_loss_cap, 2),
            "remaining_loss_budget": total_remaining_budget,
            "loss_used_pct": total_loss_used_pct,
            "circuit_breaker_hit": any_circuit_breaker,
        },
        "strategies": strategy_summaries,
        "open_positions": open_positions,
        "trades": trades,
        "events": _read_daily_csv_events(data_dir, trading_date),
        "broker": broker_data,
    }
