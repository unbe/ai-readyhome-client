# Project Memory — `pyreadyhome`

Source of truth for the protocol reverse-engineered from `readyhome+_3.5.0_APKPure.xapk` (`com.hastobe.wwzenergieag`, versionCode `332400`, versionName `3.5.0`, built on the has.to.be / ChargePoint Austria `be.ENERGISED` / `eDriver.APP` platform) and the architecture of the `pyreadyhome` Python client. See `ARCHITECTURE.md` for the complete catalog of endpoints, WWZ feature flags, all 59 GraphQL operations, 32 fragments, 17 input types, and 19 enums.

## Backend & Transport

- **GraphQL endpoint:** `https://wwz.v2.api.htb.services/graphql/` (from `BrandingHolder`)
- **Subscriptions endpoint:** `https://wwz.v2.api.htb.services/subscriptions` (not needed; app uses polling for start status and active sessions)
- **Headers (`UserAgentInterceptor`):**
  - `User-Agent`: `com.hastobe.wwzenergieag/332400 (Android; Linux; Python) Version/3.5.0`
  - `Accept-Language`: language tag (e.g. `en-US`)
  - `Content-Type`: `application/json`

## Authentication (`BrandingHolder`, `LoginApi`, `RefreshApi`, `RequestAuthInterceptor`, `RequestRetryAuthenticator`)

1. **`initSession` requires a static RS512 init JWT (`scope: "INI"`):**
   - `BrandingHolder` embeds a static JWT (`iss: "wwz.v2.api.htb.services"`, `aud: ["8bf653aa-5009-4f64-bc1f-fc98030bb21e"]`) sent as `Authorization: Bearer <DEFAULT_LOGIN_TOKEN>` on `initSession($username: String!, $password: String!)` and `initAnonymousSession`.
   - Errors with `extensions.code == "EMAIL_CONFIRMATION_REQUIRED"` map to `EmailConfirmationRequiredError`.
2. **Authenticated requests & refresh flow:**
   - All normal queries/mutations send `Authorization: Bearer <sessionToken>`.
   - On HTTP `401`, `renewSession` is called with `Authorization: Bearer <refreshToken>` (no variables) to obtain a new `{sessionToken, refreshToken}` pair, then the original request is retried once.

## QR / EVSE-ID Parsing (`RegexUtils`, `QrScanActivity`)

- `QrScanActivity` extracts an EVSE-ID from scanned QR text/URLs using `RegexUtils.EVSEID_REGEX` (4 regex patterns joined with `|`), then calls `connectorForEvseid($evseId: String!)`.
- `pyreadyhome.qr.extract_evse_id` and `normalize_evse_id` mirror those exact 4 patterns.

## Domain Models & Critical Edge Cases

- **Card `tagId` vs `id`/`number` (`PaymentCardsApi`, `TarifPickerController`):**
  - `availableCardsForCharging($connectorId: String!)` returns `CardForChargingProcess` entries. The value passed as `tagId` to `attemptStartCharging` (or `Authorization.identifier` in `startCharging`) is `BaseCardInterface.tagId`, **not** `id` or `number`.
  - Cards can have `preauthRequired: true`; `ReadyHomeClient.start_charging` refuses to auto-pick a preauth-only card unless `tag_id` is passed explicitly.
- **Start Charging Flow (`TarifPickerActivity`, `StartStopChargingApi`, `ChargingSuccessViewModel`):**
  - Primary non-preauth flow:
    1. `attemptStartCharging($input: AttemptRemoteStartInput!)` with `{"connectorId": ..., "tagId": ...}`.
    2. Poll `attemptStartChargingStatus($id: String!)` until `isFailure == true` (`ChargingStartError`) or `status == "charge_log_attached"` with a non-null `chargeLogId`.
    3. Poll `chargeLogByID($id: ID!)` until `chargelog.status == "started"`.
  - Legacy `startCharging($auth: Authorization, $connector: String)` uses `Authorization(identifier=tag_id, type="AUTO")` and is exposed via `ReadyHomeClient.remote_start_direct`.
- **Active Sessions & History (`ActiveChargingsApi`, `ChargingHistoryApi`):**
  - `chargeLogs($pagination: PaginationFilter, $type: ChargeLogType, $filter: ChargelogFilter)` with `pagination={"limit": 50, "offset": 0}`, `type="contact"`. Note the GraphQL field argument is named `filters: $filter` even though the operation variable is `$filter`.
  - `ActiveChargingsApi` passes `filter={"status": "started"}` (running sessions only); `ChargingHistoryApi` passes `filter={"status": "stopped"}` (completed sessions). Omitting `filter` returns both.
  - **Live API edge cases:**
    - `connectorById`, `connectorForEvseid`, and `cpById` in the APK hardcode `ignoreMarketingConfiguration: false`, which fails with `404 / CONNECTOR_FETCH_FAILED` for `accessType: INTERNAL` residential wallboxes on `connector(id: ...)`. `queries.py` sets `ignoreMarketingConfiguration: true` in `CONNECTOR_BY_ID`, `CONNECTOR_FOR_EVSEID`, and `CP_BY_ID`.
    - `BaseConnector.sortOrder` may be returned as a numeric string (e.g. `"1"`) rather than an integer (`Connector.from_dict` coerces it via `_parse_optional_int`), and `ChargeLog.connector.evseId` can be `null`.
- **Stop Charging (`ChargingStopViewModel`, `ChargeLogConverter`, `StartStopChargingApi`):**
  - **Tricky edge case:** `stopCharging($transactionID: String)` calls `remoteStop(transaction: $transactionID)`. In `ChargeLogConverter`, `BaseChargeLog.id` is mapped to `ChargeLog.uid` (while `BaseChargeLog.sessionId` is mapped to `ChargeLog.sessionID`), and `ChargingStopViewModel` passes `ChargeLog.uid` to `stopCharging`. Therefore `$transactionID` **must** be `ChargeLog.id`, **not** `ChargeLog.session_id`.

## Architecture (`pyreadyhome`)

- `config.py`: API URL, static init token, user-agent, timeout defaults.
- `exceptions.py`: typed exception hierarchy (`ReadyHomeError`, `GraphQLError`, `AuthenticationError`, `EmailConfirmationRequiredError`, `ConnectorNotFoundError`, `ChargingStartError`, `ChargingTimeoutError`, `ChargingStopError`).
- `qr.py`: `EVSEID_REGEX` extraction/normalization.
- `queries.py`: exact GraphQL operations and fragments extracted from `classes2.dex`.
- `models.py`: frozen dataclasses with defensive `.from_dict()` constructors.
- `client.py`: `ReadyHomeClient` with `requests.Session`, automatic 401 token refresh, status/session queries, and start/stop orchestration.
- `cli.py`: `readyhome` CLI with `--token-file` (default `./.readyhome.json`, saved with `0600` permissions), `--json`, `login`, `status`, `sessions` (`--status {all,started,stopped}`, `--limit`, `--offset`), `cards`, `start`, and `stop` subcommands.

## Packaging & Tooling (`uv`)

- Managed with `uv` (`pyproject.toml`, `uv.lock`, `.python-version` pinned to `3.13`, `requires-python = ">=3.10"`).
- Build backend: `hatchling` (`hatchling.build` with wheel packages `["pyreadyhome"]`).
- `[dependency-groups]` includes `dev = ["pytest>=8.0"]`.
- `.venv/` is gitignored; run commands via `uv sync` and `uv run ...`.
