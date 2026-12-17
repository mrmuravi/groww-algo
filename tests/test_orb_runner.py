"""Tests for strike selection, paper guard, state recovery, simulator, and /strategies API."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.brokers.groww_client import (
    GrowwBrokerClient,
    OptionContract,
    OrderRejectedError,
    round_to_tick,
    select_option_contract_from_records,
)
from app.core.config import Settings
from app.main import create_app
from app.services.strategy_manager import simulate_strategies
from app.strategies.base import StrategyInstanceConfig
from app.strategies.orb.engine import OpeningRange, ORBState
from app.strategies.orb.runner import (
    MockOptionsBroker,
    ORBStateStore,
    ORBStrategyRunner,
    build_synthetic_index_day,
    run_orb_simulation,
)


def _sample_instruments() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for expiry in ("2026-12-10", "2026-12-22", "2026-12-29"):
        for strike in (24050, 24100, 24150, 24200, 24250):
            for opt_type in ("CE", "PE"):
                rows.append(
                    {
                        "exchange": "NSE",
                        "segment": "FNO",
                        "underlying_symbol": "NIFTY",
                        "instrument_type": opt_type,
                        "expiry_date": expiry,
                        "strike_price": strike,
                        "lot_size": 65,
                        "trading_symbol": f"NIFTY_{expiry}_{strike}{opt_type}",
                        "groww_symbol": f"NSE-NIFTY-{expiry}-{strike}-{opt_type}",
                    }
                )
    return rows


def test_select_atm_and_1_step_itm_option_contracts() -> None:
    records = _sample_instruments()

    atm_ce = select_option_contract_from_records(
        records,
        underlying="NIFTY",
        spot_price=24142.0,
        option_type="CE",
        as_of_date=date(2026, 12, 16),
        strike_offset=0,
    )
    assert atm_ce.expiry_date == "2026-12-22"
    assert atm_ce.strike_price == 24150.0
    assert atm_ce.lot_size == 65

    itm_ce = select_option_contract_from_records(
        records,
        underlying="NIFTY",
        spot_price=24142.0,
        option_type="CE",
        as_of_date=date(2026, 12, 16),
        strike_offset=1,
    )
    assert itm_ce.strike_price == 24100.0

    itm_pe = select_option_contract_from_records(
        records,
        underlying="NIFTY",
        spot_price=24142.0,
        option_type="PE",
        as_of_date=date(2026, 12, 16),
        strike_offset=1,
    )
    assert itm_pe.strike_price == 24200.0


def test_paper_mode_never_calls_live_sdk_place_order(tmp_path: Path) -> None:
    class GuardClient:
        def __init__(self, _token: str) -> None:
            self.place_order_called = False

        def get_user_profile(self) -> dict[str, Any]:
            return {}

        def place_order(self, **_kwargs: Any) -> dict[str, Any]:
            self.place_order_called = True
            raise AssertionError("place_order must NOT be called when enable_live_orders=False")

    settings = Settings(_env_file=None, enable_live_orders=False, data_dir=str(tmp_path))
    broker = GrowwBrokerClient(settings, client_factory=GuardClient)
    contract = OptionContract(
        trading_symbol="NIFTY26D2224150CE",
        groww_symbol="NSE-NIFTY-22Dec26-24150-CE",
        exchange="NSE",
        segment="FNO",
        underlying_symbol="NIFTY",
        expiry_date="2026-12-22",
        strike_price=24150.0,
        option_type="CE",
        lot_size=65,
    )

    resp = broker.place_option_order(
        contract=contract,
        transaction_type="BUY",
        quantity=65,
        reference_price=150.0,
        reason="TEST_PAPER",
    )
    assert resp["paper"] is True
    assert resp["order_id"].startswith("PAPER-")


def test_state_store_isolation_and_daily_rollover(tmp_path: Path) -> None:
    store = ORBStateStore(tmp_path / "orb_nifty_state.json")
    state = ORBState(
        strategy_id="orb_nifty",
        trading_date="2026-12-16",
        underlying="NIFTY",
        trades_today=1,
        long_trades_today=1,
        opening_range=OpeningRange(
            high=24120.0,
            low=24020.0,
            midpoint=24070.0,
            width=100.0,
            width_pct=0.415,
            avg_volume=1000.0,
            candle_count=3,
            computed_at="2026-12-16T09:30:00+05:30",
        ),
    )
    store.save(state)

    recovered = store.load(strategy_id="orb_nifty", trading_date="2026-12-16", underlying="NIFTY")
    assert recovered.trades_today == 1
    assert recovered.opening_range is not None and recovered.opening_range.high == 24120.0

    rolled = store.load(strategy_id="orb_nifty", trading_date="2026-12-17", underlying="NIFTY")
    assert rolled.trades_today == 0
    assert rolled.opening_range is None


def test_full_day_nifty_and_banknifty_simulations() -> None:
    settings = Settings(_env_file=None)

    nifty_entry = StrategyInstanceConfig(
        id="orb_nifty",
        strategy="orb",
        enabled=True,
        index="NIFTY",
        lots=2,
    )
    nifty_res = run_orb_simulation(nifty_entry, settings)
    assert nifty_res["mode"] == "PAPER_SIMULATION"
    assert nifty_res["strategy_id"] == "orb_nifty"
    assert nifty_res["trades_today"] == 2
    assert nifty_res["trade_history"][0]["quantity"] == 130  # 2 lots * 65
    assert nifty_res["trade_history"][0]["option_type"] == "CE"
    assert nifty_res["trade_history"][0]["exit_reason"] == "TARGET_1TO2_HIT"
    assert nifty_res["trade_history"][1]["option_type"] == "PE"
    assert "1515_IST" in nifty_res["trade_history"][1]["exit_reason"]

    bn_entry = StrategyInstanceConfig(
        id="orb_banknifty",
        strategy="orb",
        enabled=True,
        index="BANKNIFTY",
        lots=1,
    )
    bn_res = run_orb_simulation(bn_entry, settings)
    assert bn_res["index"] == "BANKNIFTY"
    assert bn_res["trades_today"] == 2
    assert bn_res["trade_history"][0]["quantity"] == 30  # 1 lot * 30
    assert bn_res["trade_history"][0]["trading_symbol"].startswith("BANKNIFTY")

    sx_entry = StrategyInstanceConfig(
        id="orb_sensex",
        strategy="orb",
        enabled=True,
        index="SENSEX",
        exchange="BSE",
        lots=1,
    )
    sx_res = run_orb_simulation(sx_entry, settings)
    assert sx_res["index"] == "SENSEX"
    assert sx_res["trades_today"] == 2
    assert sx_res["trade_history"][0]["quantity"] == 20  # 1 lot * 20
    assert sx_res["trade_history"][0]["trading_symbol"].startswith("SENSEX")


def test_simulate_strategies_runs_enabled_only_by_default() -> None:
    results = simulate_strategies(Settings(_env_file=None))
    # Default config/strategies.json enables orb_sensex only (1 lot = 20 qty)
    assert [r["strategy_id"] for r in results] == ["orb_sensex"]


def test_multi_strategy_fastapi_routes(tmp_path: Path) -> None:
    app = create_app(
        Settings(_env_file=None, data_dir=str(tmp_path)),
        database_probe=lambda: None,
    )

    async def call_routes() -> tuple[
        httpx.Response, httpx.Response, httpx.Response, httpx.Response
    ]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            r_list = await client.get("/strategies")
            r_state = await client.get("/strategies/orb_nifty/state")
            r_sim = await client.post("/strategies/orb_banknifty/simulate")
            r_404 = await client.get("/strategies/does_not_exist/state")
            return r_list, r_state, r_sim, r_404

    r_list, r_state, r_sim, r_404 = asyncio.run(call_routes())
    assert r_list.status_code == 200
    body = r_list.json()
    assert body["mode"] == "PAPER"
    assert [s["id"] for s in body["strategies"]] == ["orb_nifty", "orb_banknifty", "orb_sensex"]

    assert r_state.status_code == 200
    assert r_state.json()["strategy_id"] == "orb_nifty"

    assert r_sim.status_code == 200
    assert r_sim.json()["strategy_id"] == "orb_banknifty"
    assert r_sim.json()["index"] == "BANKNIFTY"
    assert r_sim.json()["trades_today"] == 2

    assert r_404.status_code == 404


def test_round_to_tick_and_live_sl_order_payload_never_retries(tmp_path: Path) -> None:
    assert round_to_tick(271.32, 0.05) == 271.3
    assert round_to_tick(271.33, 0.05) == 271.35
    assert round_to_tick(0.01, 0.05) == 0.05

    calls: list[dict[str, Any]] = []

    class RecordingClient:
        def __init__(self, _token: str) -> None:
            self.fail_next = False

        def get_user_profile(self) -> dict[str, Any]:
            return {}

        def place_order(self, **kwargs: Any) -> dict[str, Any]:
            calls.append(kwargs)
            if self.fail_next:
                raise TimeoutError("simulated timeout")
            return {"groww_order_id": "GRW-LIVE-1", "order_status": "SUBMITTED"}

    settings = Settings(
        _env_file=None,
        enable_live_orders=True,
        data_dir=str(tmp_path),
        groww_auth_mode="api_key",
        groww_api_key="k",
        groww_api_secret="s",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=lambda **_: "tok",
        client_factory=RecordingClient,
    )
    broker.authenticate()

    contract = OptionContract(
        trading_symbol="SENSEX26D1783500CE",
        groww_symbol="BSE-SENSEX-17Dec26-83500-CE",
        exchange="BSE",
        segment="FNO",
        underlying_symbol="SENSEX",
        expiry_date="2026-12-17",
        strike_price=83500.0,
        option_type="CE",
        lot_size=20,
        tick_size=0.05,
    )

    sl_resp = broker.place_option_order(
        contract=contract,
        transaction_type="SELL",
        quantity=20,
        reference_price=271.32,
        order_type="SL",
        price=265.89,
        trigger_price=271.32,
        product="MIS",
        reason="TEST_SL_LIMIT",
    )
    assert sl_resp["paper"] is False
    assert sl_resp["order_id"] == "GRW-LIVE-1"
    assert calls[-1]["order_type"] == "SL"
    assert calls[-1]["price"] == 265.9
    assert calls[-1]["trigger_price"] == 271.3

    # Verify timeout on place_order is NOT retried (strictly 1 call, no duplicate live fills)
    broker._client.fail_next = True
    try:
        broker.place_option_order(
            contract=contract,
            transaction_type="BUY",
            quantity=20,
            reference_price=339.15,
            order_type="MARKET",
            product="MIS",
        )
        raise AssertionError("Expected TimeoutError")
    except TimeoutError:
        pass
    assert len(calls) == 2


def test_runner_saves_position_if_protective_sl_fails_and_skips_exit_if_sl_filled(
    tmp_path: Path,
) -> None:
    candles = build_synthetic_index_day(date(2026, 12, 17), index="SENSEX")

    class ProtectiveSLBroker(MockOptionsBroker):
        def __init__(self) -> None:
            super().__init__(underlying="SENSEX", spot_candles=candles, lot_size=20)
            self.fail_sl = True
            self.sl_status = "EXECUTED"

        def place_option_order(self, **kwargs: Any) -> dict[str, Any]:
            if kwargs.get("order_type") == "SL" and self.fail_sl:
                raise RuntimeError("Exchange rejected SL")
            return super().place_option_order(**kwargs)

        def get_order_status(self, *, order_id: str, segment: str = "FNO") -> dict[str, Any]:
            del order_id, segment
            return {"order_status": self.sl_status, "average_fill_price": 120.0}

    broker = ProtectiveSLBroker()
    settings = Settings(_env_file=None, enable_live_orders=False, data_dir=str(tmp_path))
    cfg = StrategyInstanceConfig(
        id="orb_sensex",
        strategy="orb",
        enabled=True,
        index="SENSEX",
        exchange="BSE",
        lots=1,
    )
    clock_ref = [candles[0]["timestamp"]]
    runner = ORBStrategyRunner(
        instance_config=cfg,
        settings=settings,
        broker=broker,
        data_dir=tmp_path,
        clock=lambda: clock_ref[0],
    )

    # Run until entry triggers (4th bar = 09:30-09:35 IST breakout, closed at 09:35)
    for bar in candles[:4]:
        bar_close = bar["timestamp"] + timedelta(minutes=5)
        clock_ref[0] = bar_close
        broker.set_clock(bar_close)
        status = runner.run_tick()

    assert status.startswith("ENTERED:BUY_CE:")
    # Verify entry used Marketable Limit (1.5% slippage cap) instead of raw MARKET
    assert broker.orders[0]["order_type"] == "LIMIT"
    assert broker.orders[0]["price"] is not None and broker.orders[0]["price"] > 150.0
    assert runner.state.open_position is not None
    assert runner.state.open_position.sl_order_id is None
    assert runner.state.trades_today == 1

    # Now simulate a position with a resting SL order and verify TSL modifies broker SL
    modified_calls: list[dict[str, Any]] = []
    broker.modify_option_order = lambda **kw: modified_calls.append(kw) or {"status": "MODIFIED"}
    runner.state.open_position.sl_order_id = "SL-LIVE-1"
    # Move spot to trigger 1:1 TSL without hitting 1:2 target
    runner.state.open_position.option_breakeven_trigger = 160.0
    runner.state.open_position.option_target = 500.0
    runner.state.open_position.spot_target = 99999.0
    clock_ref[0] = candles[4]["timestamp"] + timedelta(minutes=5)
    broker.set_clock(clock_ref[0])
    runner.run_tick()
    assert runner.state.open_position.trailing_sl_active is True
    assert len(modified_calls) == 1
    assert modified_calls[0]["order_id"] == "SL-LIVE-1"
    assert modified_calls[0]["trigger_price"] == round_to_tick(
        runner.state.open_position.entry_premium, 0.05
    )

    # Now verify already-executed broker SL prevents duplicate SELL exit order
    runner.state.open_position.sl_order_id = "SL-ALREADY-FILLED"
    orders_before_exit = len(broker.orders)
    clock_ref[0] = candles[6]["timestamp"] + timedelta(minutes=5)
    broker.set_clock(clock_ref[0])
    runner._exit_open_position(
        current_dt=clock_ref[0],
        spot_ltp=79500.0,
        option_ltp=120.0,
        reason="OPTION_SL_HIT",
    )
    assert runner.state.open_position is None
    # No duplicate SELL order placed because broker reported SL order already EXECUTED
    assert len(broker.orders) == orders_before_exit


def test_live_order_verifies_fill_price_and_raises_on_broker_rejection(tmp_path: Path) -> None:
    class FillCheckClient:
        def __init__(self, _token: str) -> None:
            self.status_to_return = {"order_status": "EXECUTED", "average_fill_price": 344.25}

        def get_user_profile(self) -> dict[str, Any]:
            return {}

        def place_order(self, **_kwargs: Any) -> dict[str, Any]:
            return {"groww_order_id": "GRW-CHK-1", "order_status": "SUBMITTED"}

        def get_order_status(self, **_kwargs: Any) -> dict[str, Any]:
            return self.status_to_return

    settings = Settings(
        _env_file=None,
        enable_live_orders=True,
        data_dir=str(tmp_path),
        groww_auth_mode="api_key",
        groww_api_key="k",
        groww_api_secret="s",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=lambda **_: "tok",
        client_factory=FillCheckClient,
        sleep_fn=lambda _: None,
    )
    broker.authenticate()
    contract = OptionContract(
        trading_symbol="SENSEX26D1783500CE",
        groww_symbol="BSE-SENSEX-17Dec26-83500-CE",
        exchange="BSE",
        segment="FNO",
        underlying_symbol="SENSEX",
        expiry_date="2026-12-17",
        strike_price=83500.0,
        option_type="CE",
        lot_size=20,
    )

    filled = broker.place_option_order(
        contract=contract,
        transaction_type="BUY",
        quantity=20,
        reference_price=339.15,
        order_type="LIMIT",
        price=344.25,
        verify_fill=True,
    )
    assert filled["filled_price"] == 344.25
    assert filled["status"] == "EXECUTED"

    broker._client.status_to_return = {"order_status": "REJECTED", "remark": "Insufficient margin"}
    with pytest.raises(OrderRejectedError, match="Insufficient margin"):
        broker.place_option_order(
            contract=contract,
            transaction_type="BUY",
            quantity=20,
            reference_price=339.15,
            order_type="LIMIT",
            price=344.25,
            verify_fill=True,
        )
