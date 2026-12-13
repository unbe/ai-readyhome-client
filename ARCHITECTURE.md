# Architecture & API Reference

Technical reference for `pyreadyhome` and the underlying **WWZ readyhome+** backend API, reverse-engineered from `readyhome+_3.5.0_APKPure.xapk` (`com.hastobe.wwzenergieag`, `versionCode` `332400`, `versionName` `3.5.0`), a white-label Android app built by ChargePoint Austria GmbH (formerly *has·to·be gmbh*) on the **be.ENERGISED / eDriver.APP** platform.

---

## 1. Client Architecture (`pyreadyhome`)

```text
+-------------------+       HTTPS POST (JSON GraphQL)       +-----------------------------------------+
|  CLI / Python API | ------------------------------------> | https://wwz.v2.api.htb.services/graphql/ |
|  ReadyHomeClient  | <------------------------------------ |   be.ENERGISED v2 GraphQL Gateway       |
+-------------------+   JWT Bearer auth + 401 renewSession  +-----------------------------------------+
```

| Module | Responsibility |
| --- | --- |
| [config.py](pyreadyhome/config.py) | Default GraphQL URL, static `INI` login JWT, `User-Agent`, `Accept-Language`, and timeout constants. |
| [queries.py](pyreadyhome/queries.py) | Exact GraphQL query and mutation documents + fragment definitions extracted from `classes2.dex`. |
| [models.py](pyreadyhome/models.py) | Frozen dataclasses (`SessionTokens`, `ChargingPoint`, `Connector`, `ConnectorType`, `PaymentCard`, `ChargingRate`, `CurrencyAmount`, `ChargeLog`, `ChargerStatus`, `RemoteStartAttempt`, `RemoteStartResult`, `RemoteStopResult`) with defensive `.from_dict()` parsing. |
| [qr.py](pyreadyhome/qr.py) | EVSE-ID extraction and normalization mirroring `RegexUtils.EVSEID_REGEX`. |
| [exceptions.py](pyreadyhome/exceptions.py) | Typed exception hierarchy (`ReadyHomeError`, `GraphQLError`, `AuthenticationError`, `EmailConfirmationRequiredError`, `ConnectorNotFoundError`, `ChargingStartError`, `ChargingTimeoutError`, `ChargingStopError`). |
| [client.py](pyreadyhome/client.py) | `ReadyHomeClient` (`requests.Session` transport, automatic HTTP `401` token refresh, charger/session lookups, and start/stop polling orchestration). |
| [cli.py](pyreadyhome/cli.py) | `readyhome` CLI (`login`, `status`, `sessions`, `cards`, `start`, `stop`), `--ask-password` terminal prompt, and `./.readyhome.json` token persistence (`0600`). |

---

## 2. Endpoints & External URLs

All URLs below were extracted from `BrandingHolder`, `AppModule`, `ForceUpdateRepo`, and `BuildConfig` in the APK:

| Endpoint / URL | Protocol / Method | Purpose in Android App | Used by `pyreadyhome` |
| --- | --- | --- | --- |
| `https://wwz.v2.api.htb.services/graphql/` | HTTPS `POST` (JSON) | Primary GraphQL API for auth, chargers, cards, sessions, start/stop | **Yes** (`DEFAULT_GRAPHQL_URL`) |
| `https://wwz.v2.api.htb.services/subscriptions` | GraphQL Subscriptions (WS) | Configured in `BrandingConfig`; `WatchCPApi` currently uses an RxJava `Observable.timer` poll stub rather than active subscriptions | No (client uses HTTP polling) |
| `https://wwz.v2.api.htb.services/appversion/` | HTTPS `GET` (via Retrofit) | Force-update check (`ForceUpdateRepo.EnvironmentApi` -> `VersionResult.android.minVersionCode`) | No |
| `http://wwz.beenergised.cloud/auth/password_reset` | Web link | Password reset page | No |
| `https://www.wwz.ch/registrierung-app-e-mobility` | Web link | Alternative WWZ e-mobility registration URL (`register_via_alternative_url`) | No |
| `https://maps.googleapis.com/maps/api/directions/json` | HTTPS `GET` | Google Maps driving directions to a charging station (`DirectionsInitializer`) | No |
| `https://public.allaboutapps.at` | Retrofit base URL | Default Retrofit placeholder base URL overridden by `@Url` in `ForceUpdateRepo` / Google Directions | No |
| `operations.elektromobilitaet@wwz.ch` | Support email | Operator support contact embedded in `BrandingConfig` | No |

---

## 3. WWZ `readyhome+` Feature Flags (`BuildConfig.FEATURE_REQUIREMENTS`)

Because the APK is a shared white-label codebase, the GraphQL schema and generated Apollo operations include features that WWZ enables or disables via `BuildConfig.FEATURE_REQUIREMENTS`:

| Enabled (`True`) | Disabled (`False`) |
| --- | --- |
| `filter`, `cpfavorite`, `charts`, `chargehistory`, `register`, `register_via_alternative_url`, `menu_stats`, `settings`, `userRegistration`, `companyRegistration`, `registerSuccessDialog`, `cpRoute`, `searchedLocationMarker` | `cpwatch`, `contracts`, `createContracts`, `bills`, `menu_car`, `anonymous`, `directPayment`, `editProfile` |

This explains why operations for SEPA/postpaid contracts, invoices, direct payment, and anonymous sessions exist in the APK's Apollo codegen even though WWZ disables them in the app UI.

---

## 4. Transport, Headers & Authentication

### HTTP Request Format

Requests to `https://wwz.v2.api.htb.services/graphql/` are standard JSON GraphQL `POST` requests:

```json
{
  "operationName": "connectorForEvseid",
  "query": "query connectorForEvseid($evseId: String!) { ... }",
  "variables": { "evseId": "CH*WWZ*E123456" }
}
```

Headers sent by the app (`UserAgentInterceptor` + `RequestAuthInterceptor`):
- `User-Agent`: app sends `com.hastobe.wwzenergieag/332400 (Android; Linux; Python) Version/3.5.0`; `pyreadyhome` defaults to `pyreadyhome/<__version__>` (the backend does not enforce the Android app's `User-Agent`)
- `Accept-Language`: `en-US` (configurable on `ReadyHomeClient`)
- `Content-Type`: `application/json`
- `Authorization`: `Bearer <token>`

### Four-Tier Authorization & Side-by-Side Token Lifecycle

1. **No Header:** All GraphQL fields return `FORBIDDEN`.
2. **Initial Login Token (`AuthScope.INIT` / `DEFAULT_LOGIN_TOKEN`):**
   - Embedded in `BrandingHolder` as a static RS512 JWT (`scope: "INI"`, `iss: "wwz.v2.api.htb.services"`, `aud: ["8bf653aa-5009-4f64-bc1f-fc98030bb21e"]`).
   - Sent in `Authorization: Bearer <DEFAULT_LOGIN_TOKEN>` for `initSession` and `initAnonymousSession` (also allows `settings`).
   - If the account has not confirmed its email, `errors[0].extensions` includes `"EMAIL_CONFIRMATION_REQUIRED"` (`EmailConfirmationRequiredError`).
3. **Anonymous Session (`AuthScope.ANONYMOUS` / `ANYM`):**
   - Acquired via `initAnonymousSession` (no user credentials required; 24-hour TTL).
   - Grants read-only access to `connector`, `connectorByEvseId`, `cp`, `cpCapabilities`, `settings`, and map/filter/occupancy queries; user-scoped fields (`chargelogsPaged`, `availableCardsForChargingProcess`, `cardsPaged`, `contact`) return `FORBIDDEN`.
   - `pyreadyhome` stores `anon_session_token` / `anon_refresh_token` side by side with user tokens, auto-acquires an `ANYM` session on first anonymous call if missing, and refreshes via `renewSession` on HTTP `401` using `anon_refresh_token`. **Never** falls back to user tokens.
4. **User Session (`AuthScope.USER`):**
   - Acquired via `initSession(username, password)` and stored in `session_token` / `refresh_token`.
   - Required for user-scoped queries and mutations (`userdata`, `chargeLogs`, `chargeLogByID`, `availableCardsForCharging`, `loadCards`, `attemptStartCharging`, `attemptStartChargingStatus`, `startCharging`, `stopCharging`).
   - On HTTP `401` (`RequestRetryAuthenticator`), the client calls `renewSession` with `Authorization: Bearer <refresh_token>`, stores the updated pair, and retries once. **Never** falls back to anonymous tokens.

---

## 5. Charging Flows & Live API Quirks

### Starting a Session (`TarifPickerActivity` -> `ChargingSuccessViewModel`)

1. **Resolve connector:** Look up via `connectorForEvseid($evseId)` (or `connectorById`).
2. **Select payment tag:** Query `availableCardsForCharging($connectorId)`. Pass `BaseCardInterface.tagId` (**not** `id` or `number`). `ReadyHomeClient.start_charging()` automatically selects the first active card where `preauthRequired` is `False` unless `tag_id` is passed explicitly.
3. **Two-phase async start (default):**
   - Call `attemptStartCharging($input: {connectorId, tagId})`.
   - Poll `attemptStartChargingStatus($id)` until `isFailure == true` (`ChargingStartError`) or `status == "charge_log_attached"` with a non-null `chargeLogId`.
   - Poll `chargeLogByID($id: chargeLogId)` until `chargelog.status == "started"`.
4. **Alternative flows in the schema:**
   - `startCharging`: Legacy synchronous `remoteStart(authorization: {identifier, type: AUTO}, connector)` (exposed as `ReadyHomeClient.remote_start_direct()`).
   - `startChargingWithPreauth` + `startChargingWithPreauthStatus`: Pre-authorization redirect flow.
   - `initDirectPaymentCharging` + `directPaymentChargingStatus`: Ad-hoc direct payment web flow (`directPayment` feature flag is `False` for WWZ).

### Stopping a Session (`ChargingStopViewModel` -> `ChargeLogConverter`)

- Calls `stopCharging($transactionID)` (`remoteStop(transaction: $transactionID)`).
- **Critical:** `$transactionID` must be **`ChargeLog.id`** (`BaseChargeLog.id`, mapped to `ChargeLog.uid` in the Android app), **not** `ChargeLog.sessionId`.

### Active Sessions vs. History (`ActiveChargingsApi` vs. `ChargingHistoryApi`)

- `chargeLogs($pagination, $type, $filter)` accepts `type: "contact"` and `filter: {status: ...}` (note: the GraphQL field argument is named `filters: $filter` even though the operation variable is `$filter`).
- `ActiveChargingsApi` passes `filter: {status: "started"}` (currently running sessions only).
- `ChargingHistoryApi` passes `filter: {status: "stopped"}` (completed sessions).
- Omitting `filter` (`status=None`) returns both active and completed sessions.

### Observed Live API Quirks

- **`ignoreMarketingConfiguration: true` required for private/residential (`INTERNAL`) connectors:** The Android APK hardcodes `ignoreMarketingConfiguration: false` in `connectorById`, `connectorForEvseid`, and `cpById`. On the live WWZ backend, calling `connector(id: ..., ignoreMarketingConfiguration: false)` on an `accessType: INTERNAL` wallbox returns HTTP `200` with GraphQL error `404 / CONNECTOR_FETCH_FAILED` (`Could not find a connector with ID: ...`) because the charger is not publicly marketed. `pyreadyhome` sets `ignoreMarketingConfiguration: true` in `CONNECTOR_BY_ID`, `CONNECTOR_FOR_EVSEID`, and `CP_BY_ID` so private chargers resolve cleanly.
- `BaseConnector.sortOrder` is returned by the live API as a numeric string (e.g. `"1"`) rather than a JSON integer; `Connector.from_dict()` coerces it via `_parse_optional_int()`.
- `ChargeLog.connector.evseId` can be `null` on `chargeLogs` responses even when `connector.id` and `connector.cp` are populated.
- GraphQL responses can contain partial `data` alongside non-fatal `errors` entries; `ReadyHomeClient._execute()` only raises `GraphQLError` when `errors` is non-empty and `data` is missing or all top-level fields are `null`.

---

## 6. Complete GraphQL Operations Catalog (59 Operations)

All 59 Apollo GraphQL operations compiled into `classes2.dex` are listed below, grouped by domain, along with current `pyreadyhome` coverage.

### Authentication & Session (5)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `initSession` | `mutation` | `initSession(username: String!, password: String!)` | `...SessionResponse` | `ReadyHomeClient.login()`, `readyhome login` |
| `renewSession` | `mutation` | `renewSession` | `...SessionResponse` | `ReadyHomeClient.renew_session()`, auto on `401` |
| `initAnonymousSession` | `mutation` | `initAnonymousSession` | `...SessionResponse` | `ReadyHomeClient.login_anonymous()`, `readyhome login --anonymous`, auto on `AuthScope.ANONYMOUS` calls |
| `register` | `mutation` | `registerContact(contactProfile: RegisteringContactProfile, additionalFields: [AdditionalRegistrationFieldInput])` | `...BaseRegisterResponse` | Not implemented |
| `registerAndLogin` | `mutation` | `registerContactAndLogin(contactProfile: RegisteringContactProfile, additionalFields: [AdditionalRegistrationFieldInput])` | `contact { ...BaseRegisterResponse } session { ...BaseLoginResponse }` | Not implemented |

### Chargers, Connectors, Sites & Discovery (16)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `connectorForEvseid` | `query` | `connectorByEvseId(evseId: String!, ignoreMarketingConfiguration: false)` | `...BaseConnector`, `cp { ...BaseChargingPoint }` | `ReadyHomeClient.get_connector_by_evse_id()` (`AuthScope.ANONYMOUS`, overrides `ignoreMarketingConfiguration: true`), `connector`/`status`/`cards`/`start`/`stop --evse-id` |
| `connectorById` | `query` | `connector(id: ID!, ignoreMarketingConfiguration: false)` | `...BaseConnector` | `ReadyHomeClient.get_connector()` (`AuthScope.ANONYMOUS`, overrides `ignoreMarketingConfiguration: true`), `connector`/`status`/`stop --connector-id` |
| `cpById` | `query` | `cp(id: ID!, ignoreMarketingConfiguration: false)` | `...BaseChargingPoint`, `...DetailChargingPoint` | `ReadyHomeClient.get_charging_point()` (`AuthScope.ANONYMOUS`, library only; overrides `ignoreMarketingConfiguration: true`) |
| `cpCapabilities` | `query` | `cpCapabilities(id: String!)` | `{ hasRemoteCommands }` | `ReadyHomeClient.has_remote_commands()` (`AuthScope.ANONYMOUS`, library only) |
| `connectorByEvse` | `query` | `connectorByEvseId(evseId: String!, ignoreMarketingConfiguration: false)` | `...BaseConnector`, slim `cp` subset | Not implemented (`connectorForEvseid` covers this) |
| `connectors` | `query` | `connectorsPaged(pagination: PaginationFilter, ignoreMarketingConfiguration: false)` | `pagination`, `data { ...BaseConnector }` | Not implemented (map/discovery out of scope) |
| `Chargepoints` | `query` | `cpsPagedLocationBased(pagination: PaginationFilter, location: LocationFilter, filter: [ConnectorFilter], ignoreMarketingConfiguration: false)` | `pagination`, `data { ...BaseChargingPoint }` | Not implemented |
| `ChargepointsAndSites` | `query` | `cpsPagedLocationBased(...)` + `sitesPagedLocationBased(location: LocationFilter, filter: [ConnectorFilter], ignoreMarketingConfiguration: false)` | `cps`, `sites { ...BaseSite cps { ...BaseChargingPoint } }` | Not implemented |
| `cps` | `query` | `cpsPagedLocationBased(pagination: PaginationFilter, location: LocationFilter, ignoreMarketingConfiguration: false)` | `pagination`, `data { ...BaseChargingPoint }` | Not implemented |
| `Sites` | `query` | `sitesPagedLocationBased(location: LocationFilter, filter: [ConnectorFilter], ignoreMarketingConfiguration: false)` | `data { ...BaseSite cps { ...BaseChargingPoint } }` | Not implemented |
| `groupedCps` | `query` | `sitesPagedLocationBased(pagination: PaginationFilter, location: LocationFilter, ignoreMarketingConfiguration: false)` | `pagination`, `data { id latitude longitude label company scope cps { ...BaseChargingPoint } }` | Not implemented |
| `LocationsQuery` | `query` | `locationsLocationBased(pagination: PaginationFilter, location: LocationFilter, ignoreMarketingConfiguration: false)` | `pagination { ...Page }`, `locations { ...BaseLocation }` | Not implemented |
| `FavoriteCP` | `query` | `getFavouriteCps` | `[...BaseChargingPoint]` | Not implemented |
| `FavoriteCPSet` | `mutation` | `setFavouriteCps(ids: [String]!)` | `{ id isFavoured }` | Not implemented |
| `FavoriteCPUnset` | `mutation` | `unsetFavouriteCps(ids: [String]!)` | `{ id isFavoured }` | Not implemented |
| `OccupancyRate` | `query` | `cpOccupancyRate(cpId: String!, day: OccupancyDays!)` | `{ day hour occupancyRate }` | Not implemented |

### Sessions, History & Statistics (3)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `chargeLogs` | `query` | `chargelogsPaged(pagination: PaginationFilter, type: ChargeLogType, filters: ChargelogFilter)` | `pagination { ...Page }`, `data { ...BaseChargeLog }` | `ReadyHomeClient.get_charge_history()`, `get_active_sessions()`, `readyhome sessions` |
| `chargeLogByID` | `query` | `chargelog(id: ID!)` | `...BaseChargeLog` | `ReadyHomeClient.get_charge_log()` (used during `start_charging`) |
| `ChargingStatistics` | `query` | `chargingStatistics` | `{ number energyConsumption co2Saving }` | Not implemented |

### Start & Stop Charging (8)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `attemptStartCharging` | `mutation` | `attemptRemoteStart(input: AttemptRemoteStartInput!)` | `...BaseAttemptRemoteStartResponse` | `ReadyHomeClient.attempt_start_charging()`, `start_charging()`, `readyhome start` |
| `attemptStartChargingStatus` | `query` | `remoteStartAttemptStatus(id: String!)` | `...BaseAttemptRemoteStartResponse` | `ReadyHomeClient.get_start_attempt_status()`, `start_charging(wait=True)` |
| `startCharging` | `mutation` | `remoteStart(authorization: Authorization, connector: String)` | `...BaseRemoteStartResponse` | `ReadyHomeClient.remote_start_direct()` (library only) |
| `stopCharging` | `mutation` | `remoteStop(transaction: String)` | `{ status message code title }` | `ReadyHomeClient.stop_charging()`, `stop_charger()`, `readyhome stop` |
| `startChargingWithPreauth` | `mutation` | `remoteStartWithPreauth(authorization: Authorization, connector: String, preauthCurrencyAmount: CurrencyAmountInput)` | `{ message redirectUrl remoteStartPreauthId }` | Not implemented |
| `startChargingWithPreauthStatus` | `query` | `remoteStartWithPreauthStatus(remoteStartPreauthId: String!)` | `...BaseRemoteStartResponse` | Not implemented |
| `initDirectPaymentCharging` | `mutation` | `initDirectPaymentCharging(connectorId: String!, rateId: String!, ratePackageId: String, cardId: String)` | `{ id link absoluteLink }` | Not implemented (`directPayment=False`) |
| `directPaymentChargingStatus` | `query` | `directPaymentChargingStatus(transactionId: String!, evseId: String!)` | `{ status message chargeLogId }` | Not implemented (`directPayment=False`) |

### Cards, Tariffs, Preauth & Contracts (14)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `availableCardsForCharging` | `query` | `availableCardsForChargingProcess(connectorId: String!)` | `[...CardForCharging]` | `ReadyHomeClient.get_available_cards()`, `readyhome cards --evse-id\|--connector-id` |
| `loadCards` | `query` | `cardsPaged` | `data { ...BaseCard }` | `ReadyHomeClient.get_cards()`, `readyhome cards` |
| `loadCardsPaged` | `query` | `cardsPaged(pagination: PaginationFilter)` | `pagination { ...Page }`, `data { ...BaseCard }` | Not implemented |
| `updateCard` | `mutation` | `updateCard(input: UpdateCardInput!)` | `{ expiryDate id label message number status tagId type }` | Not implemented |
| `contractRates` | `query` | `contractRateOptions` | `[...BaseRateOption]` | Not implemented (`createContracts=False`) |
| `ratePackageByConnectorId` | `query` | `ratePackageByConnectorId(id: String!)` | `...BaseRatePackage` | Not implemented (`directPayment=False`) |
| `hasPaymentMedium` | `query` | `hasPaymentMedium` | `Boolean` | Not implemented |
| `paymentMethods` | `query` | `contractPaymentMethods` | `[...BasePaymentMethod]` | Not implemented |
| `creditcard` | `query` | `paymentMethods` | `{ hostedSession { ...HostedSessionFragment } nativeSession { sessionId registeredPaymentsMethods { links { self } label maskedAccount { displayLabel holderName number expiryMonth expiryYear } } } }` | Not implemented |
| `sepaContract` | `query` | `bankAccount` | `{ iban bic accountHolder bank }` | Not implemented |
| `registerPaymentMethod` | `mutation` | `registerPaymentMethod(rateId: String!, customerReference: String!, callbackType: PaymentCallbackType!)` | `{ id link absoluteLink }` | Not implemented |
| `authenticationMediaContract` | `mutation` | `createAuthenticationMedia(authenticationMedia: authenticationMediaContract!)` | `{ customerReference id rateId }` | Not implemented |
| `createPostPaidContract` | `mutation` | `createPostpaidContract(postpaidContract: creatingPostpaidContract)` | `...CreatePostPaidContractResponse` | Not implemented |
| `createSepaContract` | `mutation` | `createSepaContract(sepaContract: creatingSepaContract)` | `...CreateSepaContractResponse` | Not implemented |

### User Profile, Registration, Billing & Legal (9)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `userdata` | `query` | `contact` | `...BaseContact` | `ReadyHomeClient.get_user()` (library only) |
| `changeUserdata` | `mutation` | `updateContact(contactProfile: ContactProfile!)` | `{ error { code response { status statusText } } profile { ...BaseContact } }` | Not implemented |
| `deleteContact` | `mutation` | `deleteContact` | `{ error { code response { status statusText } } }` | Not implemented |
| `documents` | `query` | `accountDocumentsPaged(pagination: PaginationFilter)` | `pagination { ...Page }`, `data { ...BaseAccountDocument }` | Not implemented (`bills=False`) |
| `legalDocuments` | `query` | `legalDocuments(type: LegalDocumentTypeEnum)` | `[...BaseLegalDocument]` | Not implemented |
| `acceptLegalDocument` | `mutation` | `acceptLegalDocument(id: String!)` | `{ message status }` | Not implemented |
| `termsAndConditions` | `query` | `termsAndConditions` | `[...BaseLegalDocument]` | Not implemented |
| `acceptTermsAndConditions` | `mutation` | `acceptTermsAndConditions(id: String!)` | `{ message status }` | Not implemented |
| `getAdditionalFields` | `query` | `additionalRegistrationFields` | `{ name value description required type }` | Not implemented |

### Settings, Currencies & Filters (4)

| Operation | Type | Root Field & Variables | Returns / Fragments | `pyreadyhome` Coverage |
| --- | --- | --- | --- | --- |
| `availableCurrencies` | `query` | `availableCurrencies` | `{ data { currency { isoCode } } }` | Not implemented |
| `loadFilterOptions` | `query` | `filters` | `[...BaseFilter]` | Not implemented |
| `loadSettings` | `query` | `settings` | `{ key value }` | Not implemented |
| `settings` | `query` | `settings` | `{ key value }` | Not implemented |

---

## 7. GraphQL Objects & Fragments Reference (32 Fragments)

Exact fragment definitions used across the operations above:

### Auth & User Objects
- **`SessionResponse`** (`SessionAuthenticationResponse`): `sessionToken`, `refreshToken`
- **`BaseLoginResponse`** (`UserLoginAuthenticationResponse`): `sessionToken`, `refreshToken`, `error { ...BaseError }`
- **`BaseContact`** (`Contact`): `id`, `isCompany`, `firstName`, `name`, `vat`, `phone`, `mobile`, `email`, `language`, `gender`, `birthday`, `createdAt`, `updatedAt`, `termsAndConditionsAccepted`, `legalDocumentsAccepted { legalDocumentAccepted legalDocumentType }`, `isDeactivated`, `address { street zip city state country }`, `currency { isoCode }`
- **`BaseRegisterResponse`** (`ContactResponse`): `profile { ...BaseContact }`, `error { ...BaseError }`
- **`BaseLegalDocument`** (`LegalDocument`): `id`, `url`, `version`, `type`
- **`BaseAccountDocument`** (`AccountDocument`): `id`, `type`, `title`, `documentDate`, `downloadLink`

### Chargers, Connectors & Locations
- **`BaseConnector`** (`Connector`): `id`, `label`, `evseId`, `status { simple }`, `connectorType { id label chargePointType maxPowerRating plugType standard }`, `sortOrder`
- **`BaseChargingPoint`** (`Cp`): `id`, `label`, `publicName`, `latitude`, `longitude`, `address`, `zip`, `city`, `country`, `status { simple }`, `connectors { ...BaseConnector }`, `siteId`, `isFavoured`, `displayAttributes { mode }`, `information { marketingDisplay }`, `accessType`
- **`DetailChargingPoint`** (`Cp`): `id`, `address`, `city`, `zip`, `country`, `isFavoured`, `information { openingTimes { description regularHours { weekday operatingHours { begin end } } exceptionalOpenings { begin end } exceptionalClosings { begin end } } payment additional marketingDisplay }`, `contact { phone email }`, `images { url }`, `connectors { ...BaseConnector }`
- **`BaseSite`** (`Site`): `id`, `label`, `latitude`, `longitude`
- **`BaseLocation`** (`Location`): `id`, `label`, `latitude`, `longitude`, `type`, `connectors { ...BaseConnector cp { ...BaseChargingPoint } }`

### Charging Sessions & Remote Commands
- **`BaseChargeLog`** (`Chargelog`): `id`, `status`, `connector { ...BaseConnector cp { id label publicName address city zip country contact { phone email } accessType } }`, `dateStart`, `dateEnd`, `energyConsumption`, `sessionId`, `cost { grossAmount currency }`
- **`BaseAttemptRemoteStartResponse`** (`AttemptRemoteStartResponse`): `chargeLogId`, `connectorId`, `failureReason`, `id`, `isFailure`, `lastSentAt`, `status`
- **`BaseRemoteStartResponse`** (`RemoteStartResponse`): `code`, `id`, `message`, `session`, `status`, `transaction`

### Cards, Rates, Payments & Contracts
- **`BaseCardInterface`** (`CardInterface`): `id`, `tagId`, `number`, `label`, `expiryDate`, `preauthRequired`, `type`
- **`CardForCharging`** (`CardForChargingProcess`): `...BaseCardInterface`, `rate { ...ChargingRate }`
- **`BaseCard`** (`Card`): `...BaseCardInterface`, `status`, `rate { ...BaseRateOption }`, `deactivationReason`
- **`CurrencyAmountDetails`** (`CurrencyAmount`): `amount`, `currency { isoCode }`
- **`ChargingRate`** (`RateDescriptionForChargingProcess`): `shortDescription`, `description`, `preauthAmount: preauthCurrencyAmount { ...CurrencyAmountDetails }`, `availablePreauthAmounts: preauthCurrencyAmounts { ...CurrencyAmountDetails }`
- **`BaseRateOption`** (`RateOption`): `id`, `name`, `description`, `shortDescription`, `preauthAmount: preauthCurrencyAmount { ...CurrencyAmountDetails }`, `availablePreauthAmounts: preauthCurrencyAmounts { ...CurrencyAmountDetails }`
- **`BaseRatePackage`** (`RatePackage`): `id`, `visibleRuntime`, `automaticStop`, `amount`, `rate { ...BaseRateOption }`
- **`BasePaymentMethod`** (`ContractPaymentMethod`): `uuid`, `applicationId`, `paymentType`, `paymentName`, `directPaymentMethod`, `cardCreateMode`, `emp`, `termsOfServiceUrl`, `termsOfUseUrl`, `createdAt`, `updatedAt`
- **`HostedSessionFragment`** (`HostedPaymentMethodGetSession`): `sessionId`, `link`
- **`CreatePostPaidContractResponse`** (`ContractPostpaidResponse`): `status`, `message`, `error { ...CreateContractError }`
- **`CreateSepaContractResponse`** (`ContractSepaResponse`): `status`, `message`, `error { ...CreateContractError }`

### Pagination, Filters & Errors
- **`Page`** (`Pagination`): `isLastPage`, `offset`, `totalCount`, `limit`
- **`BaseFilter`** (`Filter`): `label`, `slug`, `type`, `options { ...BaseFilterOptions }`
- **`BaseFilterOptions`** (`FilterOption`): `default`, `icon`, `label`, `slug`
- **`BaseError`** (`ErrorBody`): `code`, `response { status statusText body { status message } }`
- **`CreateContractError`** (`ContractErrorBody`): `code`, `response { ...CreateContractErrorResponse }`
- **`CreateContractErrorResponse`** (`ContractErrorResponse`): `status`, `statusText`, `body { ...CreateContractErrorStatus }`
- **`CreateContractErrorStatus`** (`ContractErrorResponseStatus`): `status`, `message`

---

## 8. GraphQL Input Types & Enums

### Input Types (17)

| Input Type | Fields |
| --- | --- |
| `AttemptRemoteStartInput` | `connectorId: String`, `tagId: String`, `config?: AttemptRemoteStartConfig` |
| `AttemptRemoteStartConfig` | `markedAsInvoiced?`, `ratePackage?`, `stopMinutes?`, `validUntil?` |
| `Authorization` | `identifier: String`, `type: AuthorizationType` |
| `ChargelogFilter` | `status?: ChargeLogFilterStatus` |
| `PaginationFilter` | `limit?: Int`, `offset?: Int` |
| `LocationFilter` | `latitude: Float`, `longitude: Float`, `radius: Float` |
| `ConnectorFilter` | `options?`, `slug?` |
| `CurrencyAmountInput` | `amount: Float`, `currency: CurrencyInput` |
| `CurrencyInput` | `isoCode: String` |
| `UpdateCardInput` | `cardId: String`, `label?`, `status?` |
| `authenticationMediaContract` | `customerReference: String`, `rateId: String` |
| `creatingPostpaidContract` | `id: String`, `rateId: String`, `customerReference?` |
| `creatingSepaContract` | `id: String`, `rateId: String`, `accountHolder: String`, `iban: String`, `debitType: String`, `useParent: Boolean`, `bank?`, `bic?`, `customerReference?` |
| `ContactProfile` | `id?`, `email?`, `firstName?`, `name?`, `gender?`, `birthday?`, `isCompany?`, `vat?`, `phone?`, `mobile?`, `fax?`, `language?`, `currency?`, `address?: AddressInput`, `companyId?`, `isDeactivated?` |
| `RegisteringContactProfile` | `email: String`, `password: String`, `firstName?`, `name?`, `title?`, `gender?`, `birthday?`, `isCompany?`, `vat?`, `phone?`, `mobile?`, `fax?`, `language?`, `currency?`, `address?: AddressInput`, `companyId?`, `isDeactivated?` |
| `AddressInput` | `street?`, `zip?`, `city?`, `state?`, `country?: CountryAlpha` |
| `AdditionalRegistrationFieldInput` | `name: String`, `value: String`, `required: String`, `description?`, `type?` |

### Enums (19)

| Enum | Values |
| --- | --- |
| `AccessType` | `INTERNAL`, `ROAMING` |
| `AuthorizationType` | `AUTO`, `RFID` |
| `CardStatus` | `active`, `inactive` |
| `CardStatusActionEnum` | `DEACTIVATE` |
| `CardType` | `default`, `emsp`, `roaming`, `simple`, `virtual` |
| `ChargeLogFilterStatus` | `started`, `stopped` |
| `ChargeLogType` | `contact` |
| `DisplayAttributesMode` | `DEFAULT`, `HIGHLIGHT` |
| `FilterType` | `FILTER_BY_CONNECTOR_TYPE`, `POWER_CLASS`, `TYPE_OF_CURRENT` |
| `Gender` | `company`, `diverse`, `female`, `male` |
| `LegalDocumentTypeEnum` | `PRIVACY_POLICY`, `TERMS_AND_CONDITIONS` |
| `LocationType` | `Cp`, `Site` |
| `OccupancyDays` | `ALL`, `MONDAY`, `TUESDAY`, `WEDNESDAY`, `THURSDAY`, `FRIDAY`, `SATURDAY`, `SUNDAY` |
| `PaymentCallbackType` | `HTML`, `JSON` |
| `SimpleConnectorStatus` | `Available`, `Faulted`, `Occupied`, `Unavailable` |
| `SimpleCpStatus` | `Available`, `Occupied`, `Unavailable` |
| `accountDocumentType` | `creditnote`, `delivery`, `invoice`, `offer`, `order`, `purchase` |
| `LanguageCode` | `cs_CZ`, `da_DK`, `de_DE`, `el_GR`, `en_US`, `es_ES`, `et_EE`, `fi_FI`, `fr_FR`, `hr_HR`, `hu_HU`, `it_IT`, `ja_JP`, `lt_LT`, `lv_LV`, `nl_NL`, `no_NO`, `pl_PL`, `ro_RO`, `ru_RU`, `sk_SK`, `sl_SI`, `sv_SE`, `uk_UA` |
| `CountryAlpha` | Standard ISO 3166-1 alpha-2 country codes (`CH`, `DE`, `AT`, `FR`, `IT`, etc.) |

---

## 9. QR Code / EVSE-ID Parsing (`RegexUtils.EVSEID_REGEX`)

`QrScanActivity` extracts an EVSE-ID from scanned QR text or URLs before calling `connectorForEvseid($evseId)` using these 4 regex patterns joined with `|`:

1. `[\d\w]{2}\*[\d\w]{3}\*E[\d\w*]{1,31}\*?` (matches embedded EVSE-IDs inside URLs, e.g. `CH*WWZ*E123456`)
2. `^(?:(\+?[0-9]{1,3})\*([0-9]{3,6})\*([0-9*]{1,32}))$`
3. `^(?:([A-Z]{2})\*?([A-Z0-9]{3})\*?E([A-Z0-9*]{1,30}))$`
4. `^(?:([A-Z]{2})\*?([A-Z0-9]{3})\*?E([A-Z0-9][A-Z0-9*]{0,30}))$`

`pyreadyhome.qr.extract_evse_id()` and `normalize_evse_id()` implement these exact patterns.
