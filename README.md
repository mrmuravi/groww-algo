# Groww Algo Trading — Milestone 1

This repository contains the initial application foundation only:

- FastAPI liveness and database-readiness endpoints.
- Pydantic settings loaded from environment variables and the workspace `.env`.
- SQLAlchemy engine and declarative base, with Alembic migration configuration.
- An authentication-only adapter for the installed official `growwapi` SDK.
- Mocked tests. No strategy, order submission, paper broker, or live-trading endpoint is implemented.

## Requirements

- Python 3.11 or newer.
- PostgreSQL for readiness checks and future persistence.
- Groww Trading API access and credentials only if you intend to call the authentication adapter.

The project pins `growwapi` to 1.5.0, the version inspected during this milestone. The official SDK docs show `GrowwAPI.get_access_token(...)`, `GrowwAPI(access_token)`, and `get_user_profile()`. Authentication and network behavior are mocked in tests; no broker request is made by tests or at application startup.

## Connect to a VPS over SSH (Windows)

The `scripts/connect-vps.ps1` helper reads `VPS_IP` and `VPS_USER` from the local `.env` file and passes them to Windows OpenSSH. OpenSSH's standard config file does not read `.env` values directly.

Add or update these entries in your existing local `.env` (do not replace the file):

```dotenv
VPS_IP=your_vps_public_ip
VPS_USER=root
```

The helper does not read or store an SSH password. If the VPS permits password authentication and no key is used, OpenSSH prompts for the password interactively. Do not put the root password in `.env`. Prefer key-based authentication and a non-root account for regular access.

To generate a dedicated key locally, protect it with a passphrase and never copy the private key into this repository or onto the VPS:

```powershell
$keyPath = Join-Path $HOME ".ssh\groww-vps"
New-Item -ItemType Directory -Force (Split-Path $keyPath) | Out-Null
if (Test-Path $keyPath) {
    throw "SSH key already exists at $keyPath. Choose another filename to avoid overwriting it."
}
ssh-keygen -t ed25519 -a 64 -f $keyPath -C "groww-vps"
```

Add the **public** key (`$keyPath.pub`) to the VPS account using Hostinger's SSH key management or its documented key-installation steps. Keep the matching private key on this Windows computer. Prefer a dedicated non-root Linux user for regular access.

From the repository root, connect using the `.env` IP and username:

```powershell
.\scripts\connect-vps.ps1
```

The helper uses your normal OpenSSH identities and configuration. To specify the key generated above:

```powershell
.\scripts\connect-vps.ps1 -IdentityFile "$HOME\.ssh\groww-vps"
```

For VS Code, the **Remote - SSH** extension uses the standard OpenSSH config and cannot read `.env`. To use it, add a `Host` entry in `$HOME\.ssh\config` and copy the IP and username from your local `.env` into its `HostName` and `User` fields. Open the application directory on the VPS. Restrict inbound SSH in the VPS firewall to trusted source IPs where practical, and keep the Hostinger console available until key-based login is confirmed. Never share or commit the private key.

## Setup (PowerShell)

From the repository root, create a virtual environment and install the application with its development tools:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Create `.env` from the example only when you do not already have one; this avoids overwriting existing credentials:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Set `DATABASE_URL` in `.env` to your local PostgreSQL connection. The example DSN is a placeholder, not a production credential. PostgreSQL must be running to apply migrations or for the readiness check to report success. Groww credentials are not required to start this milestone's API.

Apply the initial migration when PostgreSQL is available:

```powershell
alembic upgrade head
```

## Launch the application

Start the API from the repository root with the virtual environment activated:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The interactive API documentation is at `http://127.0.0.1:8000/docs`. Check `GET /health/live` to confirm the server responds. `GET /health/ready` checks PostgreSQL and returns HTTP 503 when the database is unavailable.

## Debug in VS Code

Install the VS Code Python extension, open this repository as the workspace, and select the `.venv` Python interpreter. A launch configuration is provided at `.vscode/launch.json`. Open **Run and Debug**, select **Debug Groww Algo API**, and start debugging. The configuration loads environment variables from `.env` and starts Uvicorn without auto-reload so breakpoints remain attached to the server process.

Set breakpoints in application code, then use the same health endpoints to exercise the running server:

```text
http://127.0.0.1:8000/health/live
http://127.0.0.1:8000/health/ready
```

Use the Postman collection described below to run the health checks as requests.

To run the application manually with auto-reload rather than under the debugger:

```powershell
uvicorn app.main:app --reload
```

## Postman API checks

Import [`postman/Groww Algo Trading API.postman_collection.json`](postman/Groww%20Algo%20Trading%20API.postman_collection.json) into Postman and run the **Health** folder against the running API. The collection variable `baseUrl` defaults to `http://localhost:8000`. The readiness test accepts either documented result: HTTP 200 when PostgreSQL is available or HTTP 503 when it is not.

## Groww authentication adapter

Select one flow with `GROWW_AUTH_MODE`:

- `totp`: requires `GROWW_TOTP_TOKEN` and `GROWW_TOTP_SECRET`.
- `api_key`: requires `GROWW_API_KEY` and `GROWW_API_SECRET`.

The API-key flow may require daily approval in Groww Cloud. The TOTP secret is used to generate a current code locally. The adapter does not log or return the access token; the SDK authentication exceptions are allowed to propagate to the caller.

Example (run deliberately from a local Python shell after configuring credentials):

```python
from app.brokers.groww_client import GrowwBrokerClient
from app.core.config import get_settings

broker = GrowwBrokerClient(get_settings())
broker.authenticate()
broker.get_user_profile()
print("Groww authentication succeeded")
```

The profile can contain account identifiers and permissions; handle it as sensitive data and do not print it to shared logs.

## Tests and checks

```powershell
pytest
ruff check .
alembic history
```

Tests use fake token providers and fake broker clients. They do not authenticate with Groww, place orders, or require production credentials.

## Security and scope

- Keep `.env` local; `.gitignore` excludes it. Never commit or log API keys, TOTP secrets, access tokens, or database passwords.
- `ENABLE_LIVE_ORDERS` defaults to `false` and is not connected to any execution path in this milestone.
- No live order endpoint or strategy startup behavior exists yet.
- The initial Alembic revision is intentionally empty: no trading-domain schema is introduced in Milestone 1.

## Milestone 2 — Multi-Strategy Index Options Engine (Paper-First)

See [`docs/orb-strategy-blueprint.md`](docs/orb-strategy-blueprint.md) for the ORB strategy specification.

- **Separate folder per strategy**: Each strategy lives in its own package under `app/strategies/<name>/` (starting with `app/strategies/orb/`), registered via `app/strategies/registry.py`.
- **Config-driven multi-strategy setup**: [`config/strategies.json`](config/strategies.json) (path configurable via `STRATEGIES_CONFIG_FILE`) activates/deactivates each strategy (`enabled`), sets its target `index` (`NIFTY`, `BANKNIFTY`, `FINNIFTY`, `MIDCPNIFTY`, `SENSEX`), `lots` (`lots × Groww lot_size`, with optional `lot_size_override`), `strike_offset`, and per-strategy `params` overrides (falling back to `.env` defaults).
- **Isolated state & logs**: Every strategy instance stores atomic crash-recovery state in `data/<strategy_id>_state.json` and trade logs in `data/<strategy_id>_trades_YYYY-MM-DD.csv`.
- **Risk & Safety**: `ENABLE_LIVE_ORDERS=false` blocks all live orders by default; ORB enforces `09:15–09:30 IST` window, `0.2%–1.5%` range filter, 5-min candle close + `1.5x` volume (or `ltp_buffer`), `20%` option SL + spot invalidation SL, `1:1` breakeven TSL, `1:2` TP, max `1 CE + 1 PE` (`2`/day), daily max loss circuit breaker, duplicate-order guard, and hard `15:15 IST` square-off.
- **CLI & API Routes**:
  - `python -m app.services.strategy_manager --list` — list all configured strategies and effective settings.
  - `python -m app.services.strategy_manager --simulate [--id orb_nifty]` — offline full-day paper simulation.
  - `python -m app.services.strategy_manager --smoke-test [--id orb_nifty]` — verifies Groww auth, ATM `CE`/`PE` strike resolution, and live market-data entitlement.
  - `GET /strategies`, `PUT /strategies`, `GET /strategies/{strategy_id}/state`, and `POST /strategies/{strategy_id}/simulate` on the FastAPI app.
- **Zero-Dependency Admin Portal**: Plain HTML5/CSS3/Vanilla JS dashboard served at `http://127.0.0.1:8000/admin` (`app/static/admin/`) with Light/Dark theme, Strategy & Feature Flag toggles, validated per-strategy configuration editor, inline paper simulator, `localStorage` + FastAPI sync, audit log, top-bar API/database/runtime/broker status and Groww refresh/Audit shortcuts, Groww F&O read-only sync with daily P&L summary, and `strategies.json` Copy/Download/Import/Reset. The Groww P&L card is populated after selecting **Connect to Groww**; unavailable unrealized P&L is not shown as zero.

Official references:

- [Groww Python SDK](https://groww.in/trade-api/docs/python-sdk)
- [Authentication and getting started](https://groww.in/trade-api/docs/python-sdk#step-3-authentication)
- [User profile API](https://groww.in/trade-api/docs/python-sdk/user)
