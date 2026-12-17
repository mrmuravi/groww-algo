from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.brokers.groww_client import (
    BrokerConfigurationError,
    BrokerNotAuthenticatedError,
    GrowwBrokerClient,
)
from app.core.config import Settings


class FakeGrowwClient:
    def __init__(self, token: str) -> None:
        self.token = token

    def get_user_profile(self) -> dict[str, Any]:
        return {"active_segments": ["CASH"]}


def test_api_key_authentication_uses_sdk_token_and_client_factories() -> None:
    calls: list[dict[str, str]] = []

    def token_provider(**kwargs: str) -> str:
        calls.append(kwargs)
        return "test-access-token"

    settings = Settings(
        _env_file=None,
        groww_auth_mode="api_key",
        groww_api_key="test-api-key",
        groww_api_secret="test-api-secret",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=token_provider,
        client_factory=FakeGrowwClient,
    )

    broker.authenticate()

    assert calls == [{"api_key": "test-api-key", "secret": "test-api-secret"}]
    assert broker.is_authenticated
    assert broker.get_user_profile() == {"active_segments": ["CASH"]}


def test_totp_authentication_generates_code_without_logging_or_returning_token() -> None:
    captured: dict[str, str] = {}

    class FixedTotp:
        def __init__(self, secret: str) -> None:
            captured["totp_secret"] = secret

        def now(self) -> str:
            return "123456"

    def token_provider(**kwargs: str) -> str:
        captured.update(kwargs)
        return "test-access-token"

    settings = Settings(
        _env_file=None,
        groww_auth_mode="totp",
        groww_totp_token="test-totp-token",
        groww_totp_secret="test-totp-secret",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=token_provider,
        client_factory=FakeGrowwClient,
        totp_factory=FixedTotp,
    )

    result = broker.authenticate()

    assert result is None
    assert captured == {
        "totp_secret": "test-totp-secret",
        "api_key": "test-totp-token",
        "totp": "123456",
    }
    assert broker.is_authenticated


def test_authentication_requires_credentials_for_selected_flow() -> None:
    broker = GrowwBrokerClient(Settings(_env_file=None))

    with pytest.raises(BrokerConfigurationError, match="GROWW_TOTP_TOKEN"):
        broker.authenticate()


def test_profile_requires_authentication() -> None:
    broker = GrowwBrokerClient(Settings(_env_file=None))

    with pytest.raises(BrokerNotAuthenticatedError):
        broker.get_user_profile()


def test_invalid_sdk_token_is_rejected() -> None:
    settings = Settings(
        _env_file=None,
        groww_auth_mode="api_key",
        groww_api_key="test-api-key",
        groww_api_secret="test-api-secret",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=lambda **_: {"unexpected": "shape"},
        client_factory=FakeGrowwClient,
    )

    with pytest.raises(BrokerConfigurationError, match="invalid access token"):
        broker.authenticate()


def test_ensure_fresh_session_auto_reauthenticates_after_6am_ist() -> None:
    ist = ZoneInfo("Asia/Kolkata")
    token_calls = 0

    class FixedTotp:
        def __init__(self, _secret: str) -> None:
            pass

        def now(self) -> str:
            return "654321"

    def token_provider(**_kwargs: str) -> str:
        nonlocal token_calls
        token_calls += 1
        return f"token-{token_calls}"

    settings = Settings(
        _env_file=None,
        groww_auth_mode="totp",
        groww_totp_token="test-totp-token",
        groww_totp_secret="test-totp-secret",
    )
    broker = GrowwBrokerClient(
        settings,
        token_provider=token_provider,
        client_factory=FakeGrowwClient,
        totp_factory=FixedTotp,
    )

    # 03:45 IST -> authenticates for previous 06:00-IST epoch
    assert broker.ensure_fresh_session(datetime(2026, 12, 17, 3, 45, tzinfo=ist)) is True
    assert token_calls == 1

    # 05:59 IST -> still same session epoch (no re-auth)
    assert broker.ensure_fresh_session(datetime(2026, 12, 17, 5, 59, tzinfo=ist)) is False
    assert token_calls == 1

    # 06:00 IST -> Groww daily reset crossed -> auto re-authenticates & clears instrument cache
    broker._instrument_records = [{"trading_symbol": "STALE"}]
    assert broker.ensure_fresh_session(datetime(2026, 12, 17, 6, 0, tzinfo=ist)) is True
    assert token_calls == 2
    assert broker._instrument_records is None

    # 09:15 IST -> same day's fresh session (no re-auth)
    assert broker.ensure_fresh_session(datetime(2026, 12, 17, 9, 15, tzinfo=ist)) is False
    assert token_calls == 2
