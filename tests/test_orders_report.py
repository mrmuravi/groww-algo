from __future__ import annotations

from app.services.orders_report import _summarize_groww_positions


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
