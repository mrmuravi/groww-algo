"""Guarded runtime execution mode store (data/runtime_mode.json).

Keeps live/paper mode isolated from .env secrets and git-tracked config files,
so toggling live mode in the Admin Portal never modifies .env credentials and
acts as an instant kill-switch back to PAPER mode.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import Settings

IST = ZoneInfo("Asia/Kolkata")


def runtime_mode_file(settings: Settings) -> Path:
    return settings.data_path / "runtime_mode.json"


def get_runtime_mode(settings: Settings) -> dict[str, Any]:
    """Return effective live/paper mode (runtime_mode.json overrides .env default)."""
    path = runtime_mode_file(settings)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            enabled = bool(raw.get("enable_live_orders", False))
            return {
                "enable_live_orders": enabled,
                "mode": "LIVE" if enabled else "PAPER",
                "source": "admin_runtime",
                "updated_at": str(raw.get("updated_at", "")),
                "updated_by": str(raw.get("updated_by", "admin")),
            }
        except Exception:
            pass

    enabled = bool(settings.enable_live_orders)
    return {
        "enable_live_orders": enabled,
        "mode": "LIVE" if enabled else "PAPER",
        "source": "env_default",
        "updated_at": "",
        "updated_by": "env",
    }


def is_live_orders_enabled(settings: Settings) -> bool:
    return bool(get_runtime_mode(settings)["enable_live_orders"])


def set_runtime_mode(
    settings: Settings,
    *,
    enable_live_orders: bool,
    updated_by: str = "admin",
) -> dict[str, Any]:
    """Atomically persist runtime live/paper execution mode."""
    path = runtime_mode_file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "enable_live_orders": bool(enable_live_orders),
        "mode": "LIVE" if enable_live_orders else "PAPER",
        "source": "admin_runtime",
        "updated_at": datetime.now(IST).isoformat(),
        "updated_by": updated_by,
    }
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, indent=2) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return payload
