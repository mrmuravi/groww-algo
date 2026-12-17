"""Multi-strategy orchestrator and CLI driven by config/strategies.json.

Usage:
  python -m app.services.strategy_manager --list
  python -m app.services.strategy_manager --simulate [--id orb_nifty]
  python -m app.services.strategy_manager --smoke-test [--id orb_nifty]
  python -m app.services.strategy_manager --once
  python -m app.services.strategy_manager
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import time
from typing import Any

from growwapi import GrowwAPI

from app.brokers.groww_client import GrowwBrokerClient, MarketDataAccessError
from app.core.config import Settings, get_settings
from app.core.runtime import is_live_orders_enabled
from app.strategies.base import StrategyInstanceConfig, now_ist
from app.strategies.registry import (
    build_active_runners,
    build_strategy_runner,
    get_strategy_config_by_id,
    load_strategy_configs,
    resolve_strategy_params,
)

logger = logging.getLogger(__name__)

SAMPLE_SPOTS: dict[str, float] = {
    "NIFTY": 24000.0,
    "BANKNIFTY": 52000.0,
    "FINNIFTY": 23500.0,
    "MIDCPNIFTY": 12500.0,
    "SENSEX": 79000.0,
}


def list_configured_strategies(settings: Settings) -> list[dict[str, Any]]:
    """Return metadata and merged settings for all configured strategies."""
    entries = load_strategy_configs(settings)
    return [
        {
            "id": entry.id,
            "strategy": entry.strategy,
            "enabled": entry.enabled,
            "index": entry.index,
            "exchange": entry.exchange,
            "product": entry.product,
            "lots": entry.lots,
            "lot_size_override": entry.lot_size_override,
            "strike_offset": entry.strike_offset,
            "mode": "LIVE" if is_live_orders_enabled(settings) else "PAPER",
            "params": resolve_strategy_params(entry, settings),
        }
        for entry in entries
    ]


def simulate_strategies(
    settings: Settings,
    *,
    strategy_id: str | None = None,
) -> list[dict[str, Any]]:
    """Run offline paper simulation for one strategy id or all enabled strategies."""
    if strategy_id:
        targets = [get_strategy_config_by_id(strategy_id, settings)]
    else:
        targets = [entry for entry in load_strategy_configs(settings) if entry.enabled]

    results: list[dict[str, Any]] = []
    for entry in targets:
        runner = build_strategy_runner(entry, settings, broker=None)
        results.append(runner.simulate())
    return results


def run_smoke_test(
    settings: Settings,
    *,
    strategy_id: str | None = None,
) -> int:
    """Verify Groww auth and ATM CE/PE lookup for configured strategies."""
    entries: list[StrategyInstanceConfig]
    if strategy_id:
        entries = [get_strategy_config_by_id(strategy_id, settings)]
    else:
        entries = [entry for entry in load_strategy_configs(settings) if entry.enabled]

    print("=== GROWW MULTI-STRATEGY SMOKE TEST ===")
    print(f"IST Clock:           {now_ist().strftime('%Y-%m-%d %H:%M:%S %Z')}")
    print(f"ENABLE_LIVE_ORDERS:  {is_live_orders_enabled(settings)}")
    print(f"Strategies Config:   {settings.strategies_config_path}")
    print(f"Active Strategies:   {[e.id for e in entries]}")

    broker = GrowwBrokerClient(settings)
    broker.authenticate()
    print("Groww Auth:          OK")

    for entry in entries:
        sample_spot = SAMPLE_SPOTS.get(entry.index, 24000.0)
        ce = broker.resolve_option_contract(
            underlying=entry.index,
            spot_price=sample_spot,
            option_type="CE",
            as_of_date=now_ist().date(),
            strike_offset=entry.strike_offset,
            exchange=entry.exchange,
        )
        pe = broker.resolve_option_contract(
            underlying=entry.index,
            spot_price=sample_spot,
            option_type="PE",
            as_of_date=now_ist().date(),
            strike_offset=entry.strike_offset,
            exchange=entry.exchange,
        )
        qty = entry.resolve_quantity(ce.lot_size)
        print(
            f"[{entry.id}] {entry.strategy.upper()} on {entry.index} | "
            f"lots={entry.lots} -> qty={qty} (contract_lot={ce.lot_size}) | "
            f"CE={ce.trading_symbol} | PE={pe.trading_symbol}"
        )
        try:
            spot_ltp = broker.get_ltp(
                exchange_trading_symbol=f"{entry.exchange}_{entry.index}",
                segment=GrowwAPI.SEGMENT_CASH,
            )
            print(f"[{entry.id}] Live Spot LTP: {spot_ltp}")
        except MarketDataAccessError as exc:
            print(f"[{entry.id}] Live Market Data: NOT ENABLED ({exc})")
    return 0


def run_active_loop(settings: Settings, *, once: bool = False) -> int:
    broker = GrowwBrokerClient(settings)
    broker.ensure_fresh_session()
    cfg_path = settings.strategies_config_path
    last_cfg_mtime = cfg_path.stat().st_mtime if cfg_path.exists() else 0.0
    runners = build_active_runners(settings, broker=broker)
    if not runners:
        logger.warning("No strategies are enabled in %s.", cfg_path)
        return 0

    stop_flag = [False]

    def _on_signal(_signum: int, _frame: object) -> None:
        stop_flag[0] = True

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    while not stop_flag[0]:
        try:
            broker.ensure_fresh_session()
        except Exception as exc:
            logger.exception("Groww session refresh failed: %s", exc)

        if cfg_path.exists():
            current_mtime = cfg_path.stat().st_mtime
            if current_mtime != last_cfg_mtime:
                try:
                    runners = build_active_runners(settings, broker=broker)
                    last_cfg_mtime = current_mtime
                    logger.info(
                        "Hot-reloaded %s -> active strategies: %s",
                        cfg_path.name,
                        [r.strategy_id for r in runners],
                    )
                except Exception as exc:
                    logger.exception("Failed hot-reloading %s: %s", cfg_path, exc)

        all_done = bool(runners)
        for runner in runners:
            try:
                status = runner.run_tick()
                logger.info("[%s] tick -> %s", runner.strategy_id, status)
                if status != "FLAT_AFTER_SQUARE_OFF":
                    all_done = False
            except Exception as exc:
                all_done = False
                logger.exception("[%s] tick failed: %s", runner.strategy_id, exc)
        if once or all_done:
            break
        time.sleep(settings.poll_interval_seconds)
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    parser = argparse.ArgumentParser(description="Groww Multi-Strategy Runner")
    parser.add_argument("--list", action="store_true", help="List configured strategies")
    parser.add_argument("--simulate", action="store_true", help="Run offline paper simulation")
    parser.add_argument("--smoke-test", action="store_true", help="Verify Groww auth & contracts")
    parser.add_argument("--once", action="store_true", help="Run one tick for active strategies")
    parser.add_argument("--id", dest="strategy_id", default=None, help="Target strategy ID")
    args = parser.parse_args()

    settings = get_settings()

    if args.list:
        print(json.dumps(list_configured_strategies(settings), indent=2))
        return 0

    if args.simulate:
        results = simulate_strategies(settings, strategy_id=args.strategy_id)
        print(json.dumps(results, indent=2))
        return 0

    if args.smoke_test:
        return run_smoke_test(settings, strategy_id=args.strategy_id)

    return run_active_loop(settings, once=args.once)


if __name__ == "__main__":
    sys.exit(main())
