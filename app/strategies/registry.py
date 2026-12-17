"""Strategy registry and config/strategies.json loader."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.strategies.base import (
    OptionsBrokerAdapter,
    StrategiesSetupFile,
    StrategyInstanceConfig,
    StrategyRunnerProtocol,
)
from app.strategies.orb.config import ORBConfig
from app.strategies.orb.runner import ORBStrategyRunner


class StrategyConfigError(RuntimeError):
    """Raised when config/strategies.json is missing, malformed, or references an unknown type."""


StrategyFactory = Callable[
    [StrategyInstanceConfig, Settings, OptionsBrokerAdapter | None],
    StrategyRunnerProtocol,
]


def _build_orb_runner(
    instance: StrategyInstanceConfig,
    settings: Settings,
    broker: OptionsBrokerAdapter | None,
) -> ORBStrategyRunner:
    return ORBStrategyRunner(instance_config=instance, settings=settings, broker=broker)


# Register new strategy folders here (e.g. "vwap": _build_vwap_runner)
STRATEGY_FACTORIES: dict[str, StrategyFactory] = {
    "orb": _build_orb_runner,
}


def resolve_strategy_params(
    instance: StrategyInstanceConfig,
    settings: Settings,
) -> dict[str, Any]:
    """Return fully merged effective parameters for a strategy instance."""
    key = instance.strategy.lower()
    if key == "orb":
        return ORBConfig.from_instance(instance, settings).model_dump()
    return dict(instance.params)


def load_strategy_configs(
    settings: Settings,
    *,
    config_path: Path | None = None,
) -> list[StrategyInstanceConfig]:
    """Load and validate all strategy entries from config/strategies.json."""
    path = Path(config_path) if config_path is not None else settings.strategies_config_path
    if not path.exists():
        raise StrategyConfigError(f"Strategy setup file not found: {path}")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        setup = StrategiesSetupFile.model_validate(raw)
    except Exception as exc:
        raise StrategyConfigError(f"Invalid strategy setup file {path}: {exc}") from exc

    seen_ids: set[str] = set()
    for entry in setup.strategies:
        if entry.id in seen_ids:
            raise StrategyConfigError(f"Duplicate strategy id in {path}: {entry.id!r}")
        seen_ids.add(entry.id)
        if entry.strategy.lower() not in STRATEGY_FACTORIES:
            supported = ", ".join(sorted(STRATEGY_FACTORIES))
            raise StrategyConfigError(
                f"Unknown strategy type {entry.strategy!r} for id={entry.id!r}. "
                f"Available strategies: {supported}"
            )
    return setup.strategies


def save_strategy_configs(
    setup: StrategiesSetupFile,
    settings: Settings,
    *,
    config_path: Path | None = None,
) -> list[StrategyInstanceConfig]:
    """Validate and atomically persist strategies.json on disk."""
    if not setup.strategies:
        raise StrategyConfigError("At least one strategy entry is required.")

    seen_ids: set[str] = set()
    for entry in setup.strategies:
        if entry.id in seen_ids:
            raise StrategyConfigError(f"Duplicate strategy id: {entry.id!r}")
        seen_ids.add(entry.id)
        if entry.strategy.lower() not in STRATEGY_FACTORIES:
            supported = ", ".join(sorted(STRATEGY_FACTORIES))
            raise StrategyConfigError(
                f"Unknown strategy type {entry.strategy!r} for id={entry.id!r}. "
                f"Available strategies: {supported}"
            )
        if entry.strategy.lower() == "orb":
            # Validate merged ORB parameter bounds before saving
            ORBConfig.from_instance(entry, settings)

    path = Path(config_path) if config_path is not None else settings.strategies_config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps(setup.model_dump(), indent=2) + "\n"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return setup.strategies


def get_strategy_config_by_id(
    strategy_id: str,
    settings: Settings,
    *,
    config_path: Path | None = None,
) -> StrategyInstanceConfig:
    entries = load_strategy_configs(settings, config_path=config_path)
    for entry in entries:
        if entry.id == strategy_id:
            return entry
    raise KeyError(f"Strategy id {strategy_id!r} not found in strategy setup file.")


def build_strategy_runner(
    instance: StrategyInstanceConfig,
    settings: Settings,
    *,
    broker: OptionsBrokerAdapter | None = None,
) -> StrategyRunnerProtocol:
    key = instance.strategy.lower()
    factory = STRATEGY_FACTORIES.get(key)
    if factory is None:
        raise StrategyConfigError(f"Unknown strategy type: {instance.strategy!r}")
    return factory(instance, settings, broker)


def build_active_runners(
    settings: Settings,
    *,
    broker: OptionsBrokerAdapter | None = None,
    config_path: Path | None = None,
) -> list[StrategyRunnerProtocol]:
    """Instantiate runners only for strategies marked enabled=true in strategies.json."""
    entries = load_strategy_configs(settings, config_path=config_path)
    return [
        build_strategy_runner(entry, settings, broker=broker)
        for entry in entries
        if entry.enabled
    ]
