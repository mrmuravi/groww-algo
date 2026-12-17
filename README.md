# Groww Algo Trading

This repository contains a FastAPI Groww integration, a configurable index-options ORB strategy, and a staged technical-analysis engine. The ORB runner uses local JSON/CSV state and a Groww broker adapter. Technical indicators are pure, timeframe-agnostic calculations and are not connected to strategy execution.

The API includes liveness/readiness, runtime-mode, order/P&L, strategy configuration/state/simulation, and the Admin Portal. PostgreSQL support is limited to the existing readiness probe and migration scaffolding; no analysis tables are introduced by the indicator milestone.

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
- Live order execution is a separate existing capability controlled by runtime configuration; the indicator engine does not call it or change its setting. Verify the current runtime mode before starting any strategy runner.
- The initial Alembic revision is empty. The indicator milestone adds no database tables and does not enable PostgreSQL persistence.

## Renumbered Milestones

1. **Foundation and repository audit — complete.** FastAPI, settings, broker adapter and migration scaffolding are present.
2. **ORB strategy baseline — complete.** It uses the config-driven registry, per-strategy JSON state/CSV events, the ORB CLI and strategy API, and the Admin Portal. See [`docs/orb-strategy-blueprint.md`](docs/orb-strategy-blueprint.md) for the strategy rules and controls.
3. **Technical indicator engine — implemented.** Pure RSI, MACD, ATR, ADX/DMI, Supertrend and SMA calculations with per-bar readiness. See [`docs/indicator-conventions.md`](docs/indicator-conventions.md). These calculations are not yet wired to live or strategy data.
4. **Session structure and levels — pending.** Add multi-timeframe data validation/alignment, CPR, ORB event classification and SMA200 support/resistance state.
5. **Confluence qualification — pending.** Add deterministic regimes, direction-specific scoring, conflict/missing-data blocks and explainable snapshots.
6. **Read-only API and dashboard — pending.** Expose watchlists, levels, timeframe alignment and alerts without execution controls.
7. **Replay, paper trading and backtesting — pending.** Add reproducible simulations, costs and out-of-sample evaluation.
8. **Live readiness — gated and not authorized.** Requires a separate security/risk review and deliberate operator approval; never enabled by indicator scores.

The ORB baseline remains configured separately through [`config/strategies.json`](config/strategies.json). Indicators currently accept one ordered instrument/timeframe series at a time; the existing ORB 5-minute input is not a substitute for complete multi-timeframe history, session calendars or finalized-bar reconciliation.

Official references:

- [Groww Python SDK](https://groww.in/trade-api/docs/python-sdk)
- [Authentication and getting started](https://groww.in/trade-api/docs/python-sdk#step-3-authentication)
- [User profile API](https://groww.in/trade-api/docs/python-sdk/user)
