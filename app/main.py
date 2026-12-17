import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.database import check_database_connection, create_database_engine
from app.core.runtime import get_runtime_mode, is_live_orders_enabled, set_runtime_mode
from app.services.orders_report import build_orders_and_pnl_summary
from app.services.strategy_manager import list_configured_strategies
from app.strategies.base import StrategiesSetupFile
from app.strategies.registry import (
    StrategyConfigError,
    build_strategy_runner,
    get_strategy_config_by_id,
    save_strategy_configs,
)

logger = logging.getLogger(__name__)
ADMIN_STATIC_DIR = Path(__file__).resolve().parent / "static" / "admin"


class RuntimeModeUpdate(BaseModel):
    enable_live_orders: bool
    confirm: str = ""


def create_app(
    settings: Settings | None = None,
    *,
    database_probe: Callable[[], None] | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    engine: Engine | None = None

    if database_probe is None:

        def probe() -> None:
            nonlocal engine
            if engine is None:
                engine = create_database_engine(app_settings.database_url.get_secret_value())
            check_database_connection(engine)

    else:
        probe = database_probe

    application = FastAPI(
        title="Groww Algo Trading API",
        version="0.3.0",
        description="Groww Trading API foundation + multi-strategy engine & lightweight Admin UI.",
    )

    @application.middleware("http")
    async def no_cache_admin_assets(request: Request, call_next: Callable[..., Any]) -> Response:
        response: Response = await call_next(request)
        if (
            request.url.path.startswith("/admin")
            or request.url.path.startswith("/runtime")
            or request.url.path.startswith("/orders")
        ):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    @application.get("/health/live", tags=["health"])
    def liveness() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/health/ready", tags=["health"])
    def readiness() -> dict[str, str]:
        try:
            probe()
        except (SQLAlchemyError, ImportError) as exc:
            logger.warning("Database readiness probe failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail={"status": "not_ready", "dependency": "database"},
            ) from exc
        return {"status": "ready", "database": "available"}

    @application.get("/runtime/mode", tags=["runtime"])
    def runtime_mode_get() -> dict[str, Any]:
        return get_runtime_mode(app_settings)

    @application.post("/runtime/mode", tags=["runtime"])
    def runtime_mode_set(payload: RuntimeModeUpdate) -> dict[str, Any]:
        if payload.enable_live_orders and payload.confirm.strip().upper() != "LIVE":
            raise HTTPException(
                status_code=400,
                detail="Confirmation required: pass confirm='LIVE' to enable live order execution.",
            )
        updated = set_runtime_mode(
            app_settings,
            enable_live_orders=payload.enable_live_orders,
            updated_by="admin_portal",
        )
        logger.warning(
            "Execution mode changed via Admin Portal -> %s (enable_live_orders=%s)",
            updated["mode"],
            updated["enable_live_orders"],
        )
        return updated

    @application.get("/orders/summary", tags=["orders"])
    def orders_summary(include_broker: bool = True) -> dict[str, Any]:
        try:
            return build_orders_and_pnl_summary(
                app_settings,
                include_broker=include_broker,
            )
        except StrategyConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @application.get("/strategies", tags=["strategies"])
    def strategies_list() -> dict[str, Any]:
        try:
            items = list_configured_strategies(app_settings)
        except StrategyConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        live = is_live_orders_enabled(app_settings)
        return {
            "mode": "LIVE" if live else "PAPER",
            "enable_live_orders": live,
            "config_file": str(app_settings.strategies_config_file),
            "strategies": items,
        }

    @application.put("/strategies", tags=["strategies"])
    def strategies_update(payload: StrategiesSetupFile) -> dict[str, Any]:
        try:
            save_strategy_configs(payload, app_settings)
            items = list_configured_strategies(app_settings)
        except (StrategyConfigError, ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        live = is_live_orders_enabled(app_settings)
        return {
            "mode": "LIVE" if live else "PAPER",
            "enable_live_orders": live,
            "config_file": str(app_settings.strategies_config_file),
            "strategies": items,
        }

    @application.get("/strategies/{strategy_id}/state", tags=["strategies"])
    def strategy_state(strategy_id: str) -> dict[str, Any]:
        try:
            entry = get_strategy_config_by_id(strategy_id, app_settings)
            runner = build_strategy_runner(entry, app_settings, broker=None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except StrategyConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return runner.get_state_dict()

    @application.post("/strategies/{strategy_id}/simulate", tags=["strategies"])
    def strategy_simulate(strategy_id: str) -> dict[str, Any]:
        try:
            entry = get_strategy_config_by_id(strategy_id, app_settings)
            runner = build_strategy_runner(entry, app_settings, broker=None)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except StrategyConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return runner.simulate()

    if ADMIN_STATIC_DIR.exists():

        @application.get("/admin", include_in_schema=False)
        def admin_redirect() -> RedirectResponse:
            return RedirectResponse(url="/admin/", status_code=307)

        application.mount(
            "/admin",
            StaticFiles(directory=str(ADMIN_STATIC_DIR), html=True),
            name="admin",
        )

    return application


app = create_app()
