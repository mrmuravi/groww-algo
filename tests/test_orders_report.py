from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.core.config import Settings
from app.services import orders_report
from app.services.orders_report import _summarize_groww_positions
from app.strategies.orb.engine import ORBState, OpeningRange


def test_groww_pnl_sums_realized_when_all_positions_are_closed() -> None:
    summary = _summarize_groww_positions(
        [
            {"quantity": 0, "realised_pnl": 12000.0, "unrealised_pnl": None},
            {"quantity": 0, "realised_pnl": 1519.0, "unrealised_pnl": None},
        ]
    )

    assert summary["realized_pnl"] == 13519.0
    assert summary["unrealized_pnl"] == 0.0
    assert summary["net_pnl"] == 13519.0
    assert summary["available"] is True


def test_groww_pnl_does_not_treat_missing_open_pnl_as_zero() -> None:
    summary = _summarize_groww_positions(
        [{"quantity": 2, "realised_pnl": 125.0, "unrealised_pnl": None}]
    )

    assert summary["realized_pnl"] == 125.0
    assert summary["unrealized_pnl"] is None
    assert summary["net_pnl"] is None
    assert summary["available"] is False


def test_groww_pnl_uses_reported_open_pnl() -> None:
    summary = _summarize_groww_positions(
        [
            {"quantity": 2, "realised_pnl": 125.0, "unrealised_pnl": 50.0},
            {"quantity": -1, "realised_pnl": -25.0, "unrealised_pnl": -10.0},
        ]
    )

    assert summary["realized_pnl"] == 100.0
    assert summary["unrealized_pnl"] == 40.0
    assert summary["net_pnl"] == 140.0


def test_orders_summary_serializes_populated_opening_range(monkeypatch, tmp_path) -> None:
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    opening_range = OpeningRange(
        high=25713.8,
        low=25559.05,
        midpoint=25636.42,
        width=154.75,
        width_pct=0.6036,
        avg_volume=0.0,
        candle_count=3,
        computed_at=now.isoformat(),
    )
    state = ORBState(
        strategy_id="orb_nifty",
        trading_date=now.strftime("%Y-%m-%d"),
        underlying="NIFTY",
        opening_range=opening_range,
    )
    entry = SimpleNamespace(
        id="orb_nifty",
        index="NIFTY",
        exchange="NSE",
        enabled=True,
        lots=1,
    )
    settings = Settings(data_dir=str(tmp_path))

    monkeypatch.setattr(orders_report, "load_strategy_configs", lambda _settings: [entry])
    monkeypatch.setattr(
        orders_report,
        "resolve_strategy_params",
        lambda _entry, _settings: {"daily_max_loss": -1000.0, "max_trades_per_day": 2},
    )
    monkeypatch.setattr(
        orders_report.ORBStateStore,
        "load",
        lambda _store, **_kwargs: state,
    )
    monkeypatch.setattr(
        orders_report,
        "_fetch_live_broker_snapshot",
        lambda _settings, _open_positions: {
            "connected": True,
            "fetched_at": now.isoformat(),
            "error": "",
            "margin": {},
            "orders": [],
            "positions": [],
            "pnl_summary": None,
            "live_ltps": {},
        },
    )

    summary = orders_report.build_orders_and_pnl_summary(
        settings,
        include_broker=True,
        now=now,
    )

    assert summary["strategies"][0]["opening_range"] == {
        "high": 25713.8,
        "low": 25559.05,
        "midpoint": 25636.42,
        "width": 154.75,
        "width_pct": 0.6036,
        "avg_volume": 0.0,
        "candle_count": 3,
        "computed_at": now.isoformat(),
        "filtered_out": False,
        "filter_reason": "",
    }
    assert summary["broker"]["connected"] is True
