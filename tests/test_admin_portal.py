"""Tests for Admin Portal static assets, PUT /strategies, and guarded /runtime/mode API."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from app.core.config import Settings
from app.main import create_app
from app.strategies.base import now_ist
from app.strategies.orb.engine import OptionPosition, ORBState
from app.strategies.orb.runner import ORBStateStore


def test_admin_portal_static_assets_served() -> None:
    app = create_app(Settings(_env_file=None), database_probe=lambda: None)

    async def fetch_assets() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            follow_redirects=True,
        ) as client:
            r_html = await client.get("/admin")
            r_css = await client.get("/admin/styles.css")
            r_js = await client.get("/admin/app.js")
            return r_html, r_css, r_js

    r_html, r_css, r_js = asyncio.run(fetch_assets())
    assert r_html.status_code == 200
    assert "Groww Algo — Admin Portal" in r_html.text
    assert 'id="topbarApiStatus"' in r_html.text
    assert 'id="topbarDatabaseStatus"' in r_html.text
    assert 'id="topbarGrowwBtn"' in r_html.text
    assert 'id="topbarAuditBtn"' in r_html.text
    assert r_css.status_code == 200
    assert "--bg:" in r_css.text
    assert r_js.status_code == 200
    assert "/runtime/mode" in r_js.text


def test_put_strategies_persists_and_validates(tmp_path: Path) -> None:
    cfg_file = tmp_path / "strategies.json"
    cfg_file.write_text(
        json.dumps(
            {
                "strategies": [
                    {
                        "id": "orb_nifty",
                        "strategy": "orb",
                        "enabled": True,
                        "index": "NIFTY",
                        "lots": 1,
                        "params": {},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    app = create_app(
        Settings(
            _env_file=None,
            strategies_config_file=str(cfg_file),
            data_dir=str(tmp_path / "data"),
        ),
        database_probe=lambda: None,
    )

    valid_payload = {
        "strategies": [
            {
                "id": "orb_nifty",
                "strategy": "orb",
                "enabled": True,
                "index": "NIFTY",
                "lots": 2,
                "params": {"window_minutes": 15, "daily_max_loss": -2500.0},
            },
            {
                "id": "orb_banknifty",
                "strategy": "orb",
                "enabled": True,
                "index": "BANKNIFTY",
                "lots": 1,
                "params": {"sl_mode": "midpoint"},
            },
        ]
    }
    bad_payload = {
        "strategies": [
            {"id": "dup", "strategy": "orb", "index": "NIFTY"},
            {"id": "dup", "strategy": "orb", "index": "BANKNIFTY"},
        ]
    }

    async def exercise() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            r_put = await client.put("/strategies", json=valid_payload)
            r_get = await client.get("/strategies")
            r_bad = await client.put("/strategies", json=bad_payload)
            return r_put, r_get, r_bad

    r_put, r_get, r_bad = asyncio.run(exercise())
    assert r_put.status_code == 200
    assert [s["id"] for s in r_put.json()["strategies"]] == ["orb_nifty", "orb_banknifty"]
    assert r_get.json()["strategies"][0]["lots"] == 2
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["strategies"][1]["index"] == "BANKNIFTY"

    assert r_bad.status_code == 422
    assert "Duplicate strategy id" in r_bad.json()["detail"]


def test_runtime_live_order_toggle_requires_confirmation_and_supports_kill_switch(
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(_env_file=None, data_dir=str(tmp_path / "data")),
        database_probe=lambda: None,
    )

    async def exercise() -> tuple[
        httpx.Response, httpx.Response, httpx.Response, httpx.Response
    ]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            r_init = await client.get("/runtime/mode")
            r_unconfirmed = await client.post("/runtime/mode", json={"enable_live_orders": True})
            r_live = await client.post(
                "/runtime/mode", json={"enable_live_orders": True, "confirm": "LIVE"}
            )
            r_kill = await client.post("/runtime/mode", json={"enable_live_orders": False})
            return r_init, r_unconfirmed, r_live, r_kill

    r_init, r_unconfirmed, r_live, r_kill = asyncio.run(exercise())
    assert r_init.status_code == 200
    assert r_init.json()["mode"] == "PAPER"
    assert r_init.json()["enable_live_orders"] is False

    assert r_unconfirmed.status_code == 400
    assert "LIVE" in r_unconfirmed.json()["detail"]

    assert r_live.status_code == 200
    assert r_live.json()["mode"] == "LIVE"
    assert r_live.json()["enable_live_orders"] is True

    assert r_kill.status_code == 200
    assert r_kill.json()["mode"] == "PAPER"
    assert r_kill.json()["enable_live_orders"] is False


def test_orders_summary_reports_open_positions_trades_and_loss_budget(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    today = now_ist().strftime("%Y-%m-%d")
    store = ORBStateStore(data_dir / "orb_sensex_state.json")
    store.save(
        ORBState(
            strategy_id="orb_sensex",
            trading_date=today,
            underlying="SENSEX",
            trades_today=1,
            long_trades_today=1,
            realized_pnl=-1000.0,
            open_position=OptionPosition(
                direction="LONG",
                option_type="CE",
                trading_symbol="SENSEX26D1783500CE",
                groww_symbol="BSE-SENSEX-17Dec26-83500-CE",
                expiry_date="2026-12-17",
                strike_price=83500.0,
                quantity=20,
                entry_spot=83550.0,
                spot_sl=83300.0,
                spot_breakeven_trigger=83800.0,
                spot_target=84050.0,
                entry_premium=340.0,
                option_sl=272.0,
                option_breakeven_trigger=408.0,
                option_target=476.0,
                trailing_sl_active=False,
                entry_time=f"{today}T09:35:00+05:30",
                entry_order_id="GRW-101",
                sl_order_id="GRW-102",
                paper=False,
            ),
            trade_history=[
                {
                    "strategy_id": "orb_sensex",
                    "trading_symbol": "SENSEX26D1783500PE",
                    "quantity": 20,
                    "entry_premium": 220.0,
                    "exit_premium": 170.0,
                    "pnl": -1000.0,
                    "exit_reason": "OPTION_SL_HIT",
                    "exit_time": f"{today}T09:50:00+05:30",
                    "paper": False,
                }
            ],
        )
    )

    cfg_file = tmp_path / "strategies.json"
    cfg_file.write_text(
        json.dumps(
            {
                "strategies": [
                    {
                        "id": "orb_sensex",
                        "strategy": "orb",
                        "enabled": True,
                        "index": "SENSEX",
                        "exchange": "BSE",
                        "lots": 1,
                        "params": {"daily_max_loss": -2500.0},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    app = create_app(
        Settings(
            _env_file=None,
            strategies_config_file=str(cfg_file),
            data_dir=str(data_dir),
        ),
        database_probe=lambda: None,
    )

    async def fetch_summary() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            return await client.get("/orders/summary?include_broker=false")

    resp = asyncio.run(fetch_summary())
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["total_realized_pnl"] == -1000.0
    assert body["summary"]["daily_loss_cap"] == -2500.0
    assert body["summary"]["remaining_loss_budget"] == 1500.0
    assert body["summary"]["loss_used_pct"] == 40.0
    assert body["summary"]["losing_trades"] == 1
    assert body["summary"]["open_positions_count"] == 1
    assert body["open_positions"][0]["trading_symbol"] == "SENSEX26D1783500CE"
    assert body["trades"][0]["exit_reason"] == "OPTION_SL_HIT"
