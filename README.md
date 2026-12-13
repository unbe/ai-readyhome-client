# pyreadyhome

Python client, CLI, and Home Assistant integration replicating the **WWZ readyhome+** Android app (`com.hastobe.wwzenergieag` v3.5.0, powered by the ChargePoint / has·to·be `be.ENERGISED` GraphQL backend) for interacting with a known EV charger.

> [!WARNING]
> **AI-generated codebase:** This repository was written by AI with human guidance and **no human code review**. Review the code yourself before relying on it, and use it at your own risk.
>
> **No affiliation:** This is an unofficial project and is **not affiliated with, endorsed by, or connected to** any of the companies involved:
> - **WWZ AG / WWZ Energie AG** (operator of *readyhome+*)
> - **ChargePoint, Inc. / ChargePoint Austria GmbH** (formerly **has·to·be gmbh**, provider of the *be.ENERGISED* / *eDriver.APP* platform)

## Features

- **Charger & session status:** Check connector availability and live active charging sessions (including energy consumption and start time) by EVSE-ID, scanned QR code string/URL, or internal connector ID.
- **Start & stop charging:** Start charging on a known connector (with automatic selection of an active non-preauth payment card `tagId` and status polling until the session starts) and stop active sessions via `remoteStop`.
- **Authentication & token refresh:** Logs in with the app's `initSession` flow and automatically refreshes expired `sessionToken`s via `renewSession` on HTTP `401`.
- **QR / EVSE-ID parsing:** Extracts EVSE-IDs from raw strings or wallbox QR code URLs using the same `EVSEID_REGEX` patterns as the Android app.

> **Scope note:** Charger map discovery and location search are intentionally omitted; this client targets known chargers.

---

## Requirements & Setup

- [uv](https://docs.astral.sh/uv/)
- Python **3.10+** (`.python-version` targets `3.13`)
- `requests>=2.28` (managed automatically by `uv`)

```bash
uv sync
```

This creates `.venv`, installs `pyreadyhome` in editable mode along with its dependencies (including dev tools like `pytest`), and uses `uv.lock`.

You can run commands directly via `uv run` without activating `.venv`:

```bash
uv run readyhome --help
```

*(Alternatively, activate `.venv/bin/activate` and run `readyhome ...` directly.)*

---

## Authentication & Token Caching

Log in once and save your tokens to `./.readyhome.json` (the default token file, written with `0600` permissions and gitignored). User tokens (`session_token`, `refresh_token`) and anonymous tokens (`anon_session_token`, `anon_refresh_token`) are stored side by side:

```bash
uv run readyhome login
# or pass username directly (prompts for password without echoing):
uv run readyhome login --username you@example.com
# or acquire only an anonymous session (no user account needed, sufficient for `connector`):
uv run readyhome login --anonymous
```

Once `./.readyhome.json` exists, subsequent commands reuse the appropriate token pair automatically—no `--username`, `--password`, or `--token-file` needed. Whenever the client acquires or refreshes either token pair, it updates the token file automatically without overwriting the other pair.

You can also:
- Override the token file path with `--token-file PATH` or `READYHOME_TOKEN_FILE`.
- Authenticate non-interactively via `--username`/`--password` or `READYHOME_USERNAME`/`READYHOME_PASSWORD`.
- Prompt for a password on any command without echoing using `--ask-password`:

```bash
uv run readyhome --username you@example.com --ask-password sessions
```

---

## Identifying Your Charger

You can target a known charger using either:

- `--evse-id`: An EVSE-ID such as `CH*WWZ*E123456`, or a full QR code URL/text scanned from the wallbox sticker (e.g. `https://.../CH*WWZ*E123456`).
- `--connector-id`: The internal backend connector ID.

---

## How to Run (CLI)

Global options must come **before** the subcommand (`login` also accepts `--username`, `--password`, and `--ask-password` after the subcommand):

```text
uv run readyhome [--username USER] [--password PASS] [--ask-password] [--token-file PATH] [--json] [-v] <command> ...
```

Pass `-v` / `--verbose` before the subcommand to log raw HTTP requests and responses to `stderr` (leaving `--json` output on `stdout` clean). Running `uv run readyhome` with no arguments, `-h`, or `uv run readyhome help [COMMAND]` displays colored CLI help when writing to a terminal.

### Log in

```bash
uv run readyhome login
uv run readyhome login --anonymous
```

### Check connector details (anonymous auth only)

Reads connector status/metadata using an anonymous session (auto-acquired if needed; does not require user login):

```bash
uv run readyhome connector --connector-id "CONNECTOR_ID"
uv run readyhome connector --evse-id "CH*WWZ*E123456"
uv run readyhome connector --evse-id "CH*WWZ*E123456" --evse-id "CH*WWZ*E123457"
```

### Export nearby charge points as KML (anonymous auth only)

Queries `cpsPagedLocationBased` with `ignoreMarketingConfiguration=true` (including hidden `INTERNAL` chargers) and exports a KML file importable into Google My Maps:

```bash
uv run readyhome map --lat 47.1662 --lon 8.5155 --radius 5000 --hidden-only -o chargers.kml
uv run readyhome map --lat 47.1662 --lon 8.5155 --public-only --format text
uv run readyhome map --lat 47.1662 --lon 8.5155 --all-pages --format text
```

### Check your active charging status (user auth)

Shows your currently active charging session(s) (requires user login):

```bash
uv run readyhome status
```

Add `--json` before the subcommand for machine-readable JSON output:

```bash
uv run readyhome --json status
```

### List charging sessions (active and history)

By default `sessions` lists both active and completed sessions (`--status all`, `--limit 50`, `--offset 0`):

```bash
uv run readyhome sessions
uv run readyhome sessions --status started
uv run readyhome sessions --status stopped --limit 10 --offset 0
```

### List available payment cards / tags

List all cards on your account, or filter to cards valid for a specific charger:

```bash
uv run readyhome cards
uv run readyhome cards --evse-id "CH*WWZ*E123456"
```

### Start charging

By default, `start` picks your first active non-preauth payment card's `tagId` and polls until the session reaches `started` (up to `--timeout` seconds, default `60.0`, polling every `--poll-interval` seconds, default `2.0`):

```bash
uv run readyhome start --evse-id "CH*WWZ*E123456"
```

Useful `start` options:

- `--connector-id ID` instead of `--evse-id`
- `--tag-id TAG_ID` to specify a payment card `tagId` explicitly
- `--no-wait` to return the initial `RemoteStartAttempt` immediately without polling
- `--timeout 90 --poll-interval 3` to customize polling

### Stop charging

Stop the active session on a known charger, by specific `ChargeLog` ID, or stop all active sessions:

```bash
uv run readyhome stop --evse-id "CH*WWZ*E123456"
uv run readyhome stop --connector-id "CONNECTOR_ID"
uv run readyhome stop --charge-log-id "CHARGE_LOG_ID"
uv run readyhome stop --all
```

---

## Python Library Usage

```python
from pyreadyhome import ReadyHomeClient

with ReadyHomeClient() as client:
    # Anonymous-only calls auto-acquire an anonymous (ANYM) session (or call client.login_anonymous() explicitly):
    connector = client.get_connector("CONNECTOR_ID")
    print(connector.status)

    # 1. Authenticate user (or pass session_token/refresh_token and anon_session_token/anon_refresh_token)
    tokens = client.login("you@example.com", "your-password")

    # 2. Check status of a known charger by EVSE-ID (uses anon for connector, user auth for active session)
    status = client.get_charger_status(evse_id="CH*WWZ*E123456")
    print(status.connector_status, status.is_charging, status.energy_consumption)

    # 3. Start charging (auto-selects first active non-preauth card tagId)
    session = client.start_charging(evse_id="CH*WWZ*E123456")
    print("Started ChargeLog ID:", session.id)

    # 4. Stop charging (uses ChargeLog.id as remoteStop $transactionID)
    stop_results = client.stop_charger(evse_id="CH*WWZ*E123456")
    print(stop_results)
```

---

## Home Assistant Integration

A Home Assistant custom integration lives under `custom_components/readyhome/` (`cloud_polling`, UI Config Flow & Options Flow). It currently monitors the live status (`Available`, `Occupied`, `Faulted`, `Unavailable`) of a configured set of connectors using anonymous API access—no account credentials required:

1. Copy `custom_components/readyhome` into your Home Assistant `config/custom_components/` directory (or install from this repository).
2. Restart Home Assistant, go to **Settings → Devices & services → Add integration**, and search for **WWZ readyhome+**.
3. Enter one or more EVSE-IDs, QR URLs, or internal connector IDs (comma- or newline-separated) and the polling interval (default `120` seconds).

---

## Running Tests

All unit tests mock HTTP calls to the GraphQL API:

```bash
uv run pytest -v
# or with standard-library unittest:
uv run python -m unittest discover -s tests -v
```

---

## Architecture & API Reference

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full reverse-engineered protocol specification, including all endpoints, WWZ feature flags, all 59 GraphQL operations, object/fragment schemas, input types, enums, and `pyreadyhome` client coverage.

---

## License

Licensed under the [MIT License](LICENSE). Provided as-is, without warranty of any kind.
