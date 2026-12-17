from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    log_level: str = "INFO"
    database_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://groww:change-me@localhost:5432/groww_algo"),
        repr=False,
    )

    groww_auth_mode: Literal["totp", "api_key"] = "totp"
    groww_totp_token: SecretStr = Field(default=SecretStr(""), repr=False)
    groww_totp_secret: SecretStr = Field(default=SecretStr(""), repr=False)
    groww_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    groww_api_secret: SecretStr = Field(default=SecretStr(""), repr=False)

    enable_live_orders: bool = False

    # Multi-strategy setup file & runtime data directory
    strategies_config_file: str = "config/strategies.json"
    data_dir: str = "data"
    poll_interval_seconds: int = Field(default=5, ge=1, le=300)

    # Default ORB strategy parameters (overridable per strategy in config/strategies.json)
    orb_exchange: str = "NSE"
    orb_product: str = "MIS"
    orb_window_minutes: int = Field(default=15, ge=5, le=60)
    orb_entry_cutoff: str = "14:30"
    orb_square_off_time: str = "15:15"
    orb_candle_interval_min: int = Field(default=5, ge=1, le=30)
    orb_entry_mode: Literal["candle_close", "ltp_buffer"] = "candle_close"
    orb_buffer_pct: float = Field(default=0.0005, ge=0.0, le=0.05)
    orb_volume_multiplier: float = Field(default=1.5, ge=0.0, le=10.0)
    orb_min_range_pct: float = Field(default=0.2, ge=0.0, le=10.0)
    orb_max_range_pct: float = Field(default=1.5, ge=0.1, le=20.0)
    orb_sl_mode: Literal["range", "midpoint"] = "range"
    orb_option_sl_pct: float = Field(default=20.0, ge=1.0, le=80.0)
    orb_risk_reward: float = Field(default=2.0, ge=0.5, le=10.0)
    orb_enable_trailing_sl: bool = True
    orb_max_trades_per_day: int = Field(default=2, ge=1, le=10)
    orb_daily_max_loss: float = Field(default=-2000.0, le=0.0)

    @property
    def strategies_config_path(self) -> Path:
        raw = Path(self.strategies_config_file)
        return raw if raw.is_absolute() else PROJECT_ROOT / raw

    @property
    def data_path(self) -> Path:
        raw = Path(self.data_dir)
        return raw if raw.is_absolute() else PROJECT_ROOT / raw


@lru_cache
def get_settings() -> Settings:
    return Settings()
