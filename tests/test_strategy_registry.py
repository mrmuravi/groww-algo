"""Tests for config/strategies.json loading, activation toggles, lot sizing, and registry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import Settings
from app.strategies.base import StrategyInstanceConfig
from app.strategies.orb.config import ORBConfig
from app.strategies.registry import (
    StrategyConfigError,
    build_active_runners,
    get_strategy_config_by_id,
    load_strategy_configs,
)


def _write_setup(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "strategies.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_and_filter_active_vs_inactive_strategies(tmp_path: Path) -> None:
    cfg_path = _write_setup(
        tmp_path,
        {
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
                    "enabled": False,
                    "index": "BANKNIFTY",
                    "lots": 1,
                    "lot_size_override": 35,
                    "params": {"sl_mode": "midpoint"},
                },
            ]
        },
    )
    settings = Settings(
        _env_file=None,
        strategies_config_file=str(cfg_path),
        data_dir=str(tmp_path / "data"),
    )

    all_entries = load_strategy_configs(settings)
    assert [e.id for e in all_entries] == ["orb_nifty", "orb_banknifty"]

    active_runners = build_active_runners(settings)
    assert [r.strategy_id for r in active_runners] == ["orb_nifty"]

    # Lot sizing: lots * Groww contract lot_size vs explicit lot_size_override
    nifty = get_strategy_config_by_id("orb_nifty", settings)
    banknifty = get_strategy_config_by_id("orb_banknifty", settings)
    assert nifty.resolve_quantity(65) == 130
    assert banknifty.resolve_quantity(30) == 35

    # Per-strategy params merge cleanly with global Settings defaults
    orb_cfg = ORBConfig.from_instance(banknifty, settings)
    assert orb_cfg.index == "BANKNIFTY"
    assert orb_cfg.sl_mode == "midpoint"
    assert orb_cfg.window_minutes == settings.orb_window_minutes


def test_registry_rejects_duplicate_ids_and_unknown_strategy_types(tmp_path: Path) -> None:
    dup_path = _write_setup(
        tmp_path,
        {
            "strategies": [
                {"id": "orb_1", "strategy": "orb", "enabled": True, "index": "NIFTY"},
                {"id": "orb_1", "strategy": "orb", "enabled": False, "index": "BANKNIFTY"},
            ]
        },
    )
    settings = Settings(_env_file=None, strategies_config_file=str(dup_path))
    with pytest.raises(StrategyConfigError, match="Duplicate strategy id"):
        load_strategy_configs(settings)

    bad_path = _write_setup(
        tmp_path,
        {"strategies": [{"id": "vwap_1", "strategy": "unknown_strat", "index": "NIFTY"}]},
    )
    bad_settings = Settings(_env_file=None, strategies_config_file=str(bad_path))
    with pytest.raises(StrategyConfigError, match="Unknown strategy type"):
        load_strategy_configs(bad_settings)


def test_strategy_instance_config_defaults() -> None:
    entry = StrategyInstanceConfig(id="orb_fin", strategy="orb", index="FINNIFTY", lots=3)
    assert entry.enabled is True
    assert entry.resolve_quantity(65) == 195
