"""Python client for the WWZ readyhome+ (be.ENERGISED) GraphQL API."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from enum import Enum
from typing import Any

import requests

logger = logging.getLogger(__name__)

from . import queries
from .config import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_GRAPHQL_URL,
    DEFAULT_LOGIN_TOKEN,
    DEFAULT_TIMEOUT,
    DEFAULT_USER_AGENT,
)
from .exceptions import (
    AuthenticationError,
    ChargingStartError,
    ChargingStopError,
    ChargingTimeoutError,
    ConnectorNotFoundError,
    EmailConfirmationRequiredError,
    GraphQLError,
    ReadyHomeError,
)
from .models import (
    ChargeLog,
    ChargerStatus,
    ChargingPoint,
    Connector,
    PaymentCard,
    RemoteStartAttempt,
    RemoteStartResult,
    RemoteStopResult,
    SessionTokens,
)
from .qr import normalize_evse_id


class AuthScope(Enum):
    """Explicit authorization scope required by each GraphQL operation."""

    INIT = "init"
    ANONYMOUS = "anonymous"
    USER = "user"


class ReadyHomeClient:
    """Synchronous client replicating the readyhome+ mobile app GraphQL workflow."""

    def __init__(
        self,
        *,
        api_url: str = DEFAULT_GRAPHQL_URL,
        login_token: str = DEFAULT_LOGIN_TOKEN,
        session_token: str | None = None,
        refresh_token: str | None = None,
        anon_session_token: str | None = None,
        anon_refresh_token: str | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        accept_language: str = DEFAULT_ACCEPT_LANGUAGE,
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
    ) -> None:
        self.api_url = api_url
        self.login_token = login_token
        self.session_token = session_token
        self.refresh_token = refresh_token
        self.anon_session_token = anon_session_token
        self.anon_refresh_token = anon_refresh_token
        self.user_agent = user_agent
        self.accept_language = accept_language
        self.timeout = timeout
        self._owns_session = session is None
        self._session = session if session is not None else requests.Session()

    def __enter__(self) -> ReadyHomeClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP session if owned by this client."""
        if self._owns_session:
            self._session.close()

    def _resolve_auth_token(self, auth: AuthScope) -> str:
        if auth is AuthScope.INIT:
            return self.login_token
        if auth is AuthScope.ANONYMOUS:
            if not self.anon_session_token:
                self.login_anonymous()
            if not self.anon_session_token:
                raise AuthenticationError("Anonymous authentication failed.")
            return self.anon_session_token
        if auth is AuthScope.USER:
            if not self.session_token:
                raise AuthenticationError("User authentication required. Call login() first.")
            return self.session_token
        raise ValueError(f"Unsupported auth scope: {auth}")

    def _execute(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        operation_name: str | None = None,
        auth: AuthScope = AuthScope.USER,
        auth_token: str | None = None,
        allow_refresh: bool = True,
    ) -> dict[str, Any]:
        token = auth_token if auth_token is not None else self._resolve_auth_token(auth)
        headers = {
            "User-Agent": self.user_agent,
            "Accept-Language": self.accept_language,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }

        payload: dict[str, Any] = {
            "query": query,
            "variables": variables or {},
        }
        if operation_name:
            payload["operationName"] = operation_name

        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                ">>> POST %s\nHeaders: %s\nBody: %s",
                self.api_url,
                json.dumps(headers, ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
            )

        response = self._session.post(
            self.api_url,
            json=payload,
            headers=headers,
            timeout=self.timeout,
        )

        if logger.isEnabledFor(logging.DEBUG):
            raw_headers = getattr(response, "headers", None)
            resp_headers = (
                json.dumps(dict(raw_headers), ensure_ascii=False)
                if isinstance(raw_headers, Mapping)
                else "{}"
            )
            logger.debug(
                "<<< HTTP %s %s\nHeaders: %s\nBody: %s",
                response.status_code,
                self.api_url,
                resp_headers,
                response.text,
            )

        if response.status_code == 401 and allow_refresh and auth_token is None:
            if auth is AuthScope.USER and self.refresh_token:
                self.renew_session()
                return self._execute(
                    query,
                    variables,
                    operation_name=operation_name,
                    auth=auth,
                    allow_refresh=False,
                )
            if auth is AuthScope.ANONYMOUS and self.anon_refresh_token:
                self.renew_anonymous_session()
                return self._execute(
                    query,
                    variables,
                    operation_name=operation_name,
                    auth=auth,
                    allow_refresh=False,
                )

        if response.status_code in (401, 403):
            raise AuthenticationError(
                f"Authentication failed with HTTP {response.status_code}: {response.text}"
            )

        response.raise_for_status()
        body = response.json()
        errors = body.get("errors") or []
        data = body.get("data")

        if errors and (not isinstance(data, dict) or all(v is None for v in data.values())):
            messages = "; ".join(err.get("message", "Unknown GraphQL error") for err in errors)
            raise GraphQLError(messages, errors=errors)

        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def login(self, username: str, password: str) -> SessionTokens:
        """Authenticate with username/password and store the returned user tokens."""
        try:
            data = self._execute(
                queries.INIT_SESSION,
                {"username": username, "password": password},
                operation_name="initSession",
                auth=AuthScope.INIT,
                allow_refresh=False,
            )
        except GraphQLError as exc:
            for err in exc.errors:
                extensions = err.get("extensions") or {}
                if any(v == "EMAIL_CONFIRMATION_REQUIRED" for v in extensions.values()):
                    raise EmailConfirmationRequiredError(str(exc)) from exc
            raise AuthenticationError(str(exc)) from exc

        session_data = data.get("initSession")
        if not session_data:
            raise AuthenticationError("Login succeeded without returning session tokens.")

        tokens = SessionTokens.from_dict(session_data)
        self.session_token = tokens.session_token
        self.refresh_token = tokens.refresh_token
        return tokens

    def login_anonymous(self) -> SessionTokens:
        """Acquire an anonymous (ANYM) session without user credentials."""
        try:
            data = self._execute(
                queries.INIT_ANONYMOUS_SESSION,
                operation_name="initAnonymousSession",
                auth=AuthScope.INIT,
                allow_refresh=False,
            )
        except GraphQLError as exc:
            raise AuthenticationError(str(exc)) from exc

        session_data = data.get("initAnonymousSession")
        if not session_data:
            raise AuthenticationError("Anonymous login succeeded without returning session tokens.")

        tokens = SessionTokens.from_dict(session_data)
        self.anon_session_token = tokens.session_token
        self.anon_refresh_token = tokens.refresh_token
        return tokens

    def renew_session(self, refresh_token: str | None = None) -> SessionTokens:
        """Refresh user session and refresh tokens using the current user refresh token."""
        token = refresh_token or self.refresh_token
        if not token:
            raise AuthenticationError("No refresh token available.")

        try:
            data = self._execute(
                queries.RENEW_SESSION,
                operation_name="renewSession",
                auth_token=token,
                allow_refresh=False,
            )
        except GraphQLError as exc:
            raise AuthenticationError("Refresh token refreshing failed.") from exc

        session_data = data.get("renewSession")
        if not session_data or not session_data.get("sessionToken"):
            raise AuthenticationError("Refresh token refreshing failed.")

        tokens = SessionTokens.from_dict(session_data)
        self.session_token = tokens.session_token
        self.refresh_token = tokens.refresh_token
        return tokens

    def renew_anonymous_session(self, refresh_token: str | None = None) -> SessionTokens:
        """Refresh anonymous session and refresh tokens using the anonymous refresh token."""
        token = refresh_token or self.anon_refresh_token
        if not token:
            raise AuthenticationError("No anonymous refresh token available.")

        try:
            data = self._execute(
                queries.RENEW_SESSION,
                operation_name="renewSession",
                auth_token=token,
                allow_refresh=False,
            )
        except GraphQLError as exc:
            raise AuthenticationError("Anonymous refresh token refreshing failed.") from exc

        session_data = data.get("renewSession")
        if not session_data or not session_data.get("sessionToken"):
            raise AuthenticationError("Anonymous refresh token refreshing failed.")

        tokens = SessionTokens.from_dict(session_data)
        self.anon_session_token = tokens.session_token
        self.anon_refresh_token = tokens.refresh_token
        return tokens

    def get_user(self) -> dict[str, Any]:
        """Return the authenticated contact profile (requires user auth)."""
        data = self._execute(queries.USERDATA, operation_name="userdata", auth=AuthScope.USER)
        return data.get("contact") or {}

    # ------------------------------------------------------------------
    # Known charger & status
    # ------------------------------------------------------------------

    def get_connector_by_evse_id(self, evse_id_or_qr: str) -> Connector:
        """Resolve a connector from an EVSE-ID or scanned QR code (uses anonymous auth)."""
        evse_id = normalize_evse_id(evse_id_or_qr)
        data = self._execute(
            queries.CONNECTOR_FOR_EVSEID,
            {"evseId": evse_id},
            operation_name="connectorForEvseid",
            auth=AuthScope.ANONYMOUS,
        )
        connector_data = data.get("connectorByEvseId")
        if not connector_data:
            raise ConnectorNotFoundError(f"Connector not found for EVSE-ID: {evse_id}")
        return Connector.from_dict(connector_data)

    def get_connector(self, connector_id: str) -> Connector:
        """Fetch a connector by its internal connector ID (uses anonymous auth)."""
        data = self._execute(
            queries.CONNECTOR_BY_ID,
            {"conId": connector_id},
            operation_name="connectorById",
            auth=AuthScope.ANONYMOUS,
        )
        connector_data = data.get("connector")
        if not connector_data:
            raise ConnectorNotFoundError(f"Connector not found: {connector_id}")
        return Connector.from_dict(connector_data)

    def get_connectors_batch(
        self,
        *,
        connector_ids: Sequence[str] = (),
        evse_ids: Sequence[str] = (),
    ) -> dict[str, Connector]:
        """Fetch multiple connectors in a single aliased GraphQL request (anonymous auth)."""
        targets: list[tuple[str, str, str]] = []
        seen_keys: set[tuple[str, str]] = set()

        for raw_evse in evse_ids:
            evse_id = normalize_evse_id(raw_evse)
            key = ("evse_id", evse_id)
            if key not in seen_keys:
                seen_keys.add(key)
                targets.append((f"c{len(targets)}", "evse_id", evse_id))

        for connector_id in connector_ids:
            key = ("id", connector_id)
            if key not in seen_keys:
                seen_keys.add(key)
                targets.append((f"c{len(targets)}", "id", connector_id))

        if not targets:
            return {}

        query = queries.build_batch_connectors_query(
            [(alias, kind) for alias, kind, _ in targets]
        )
        variables = {alias: value for alias, _, value in targets}
        data = self._execute(
            query,
            variables,
            operation_name="batchConnectors",
            auth=AuthScope.ANONYMOUS,
        )

        results: dict[str, Connector] = {}
        for alias, _, _ in targets:
            connector_data = data.get(alias)
            if not connector_data:
                continue
            connector = Connector.from_dict(connector_data)
            results[connector.id] = connector
            if connector.cp and connector.cp.connectors:
                for sibling in connector.cp.connectors:
                    if sibling.id not in results:
                        results[sibling.id] = replace(sibling, cp=connector.cp)
        return results

    def get_charging_point(self, cp_id: str) -> ChargingPoint:
        """Fetch charging point details by station ID (uses anonymous auth)."""
        data = self._execute(
            queries.CP_BY_ID,
            {"cpId": cp_id},
            operation_name="cpById",
            auth=AuthScope.ANONYMOUS,
        )
        cp_data = data.get("cp")
        if not cp_data:
            raise ConnectorNotFoundError(f"Charging point not found: {cp_id}")
        return ChargingPoint.from_dict(cp_data)

    def get_charging_points(
        self,
        latitude: float,
        longitude: float,
        radius: float = 5000.0,
        *,
        limit: int = 200,
        offset: int = 0,
        ignore_marketing_configuration: bool = True,
        hidden_only: bool = False,
        fetch_all: bool = False,
        max_pages: int = 50,
    ) -> list[ChargingPoint]:
        """Fetch charging points around a location (uses anonymous auth)."""
        results: list[ChargingPoint] = []
        current_offset = offset
        pages = 0

        while True:
            data = self._execute(
                queries.CPS_PAGED_LOCATION_BASED,
                {
                    "pagination": {"limit": limit, "offset": current_offset},
                    "location": {
                        "latitude": latitude,
                        "longitude": longitude,
                        "radius": radius,
                    },
                    "ignoreMarketing": ignore_marketing_configuration,
                },
                operation_name="cpsPagedLocationBased",
                auth=AuthScope.ANONYMOUS,
            )
            paged = data.get("cpsPagedLocationBased") or {}
            raw_cps = paged.get("data") or []
            for item in raw_cps:
                if not item:
                    continue
                cp = ChargingPoint.from_dict(item)
                if hidden_only and cp.access_type != "INTERNAL":
                    continue
                results.append(cp)

            pages += 1
            pagination = paged.get("pagination") or {}
            is_last_page = bool(pagination.get("isLastPage", True))
            if not fetch_all or is_last_page or not raw_cps or pages >= max_pages:
                break
            current_offset += len(raw_cps)

        return results

    def has_remote_commands(self, cp_id: str) -> bool:
        """Check whether a charging point supports remote commands (uses anonymous auth)."""
        data = self._execute(
            queries.CP_CAPABILITIES,
            {"id": cp_id},
            operation_name="cpCapabilities",
            auth=AuthScope.ANONYMOUS,
        )
        caps = data.get("cpCapabilities") or {}
        return bool(caps.get("hasRemoteCommands", False))

    def get_charge_history(
        self,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
    ) -> list[ChargeLog]:
        """Fetch user charge logs, optionally filtered by status ('started' or 'stopped')."""
        variables: dict[str, Any] = {
            "pagination": {"limit": limit, "offset": offset},
            "type": "contact",
        }
        if status is not None:
            variables["filter"] = {"status": status}

        data = self._execute(
            queries.CHARGE_LOGS,
            variables,
            operation_name="chargeLogs",
            auth=AuthScope.USER,
        )
        paged = data.get("chargelogsPaged") or {}
        raw_logs = paged.get("data") or []
        return [ChargeLog.from_dict(item) for item in raw_logs if item]

    def get_active_sessions(self, limit: int = 50, offset: int = 0) -> list[ChargeLog]:
        """Return currently active ('started') charging sessions for the user."""
        return self.get_charge_history(limit=limit, offset=offset, status="started")

    def get_charge_log(self, charge_log_id: str) -> ChargeLog:
        """Fetch a single charge log by its ID."""
        data = self._execute(
            queries.CHARGE_LOG_BY_ID,
            {"id": charge_log_id},
            operation_name="chargeLogByID",
            auth=AuthScope.USER,
        )
        log_data = data.get("chargelog")
        if not log_data:
            raise ReadyHomeError(f"Charge log not found: {charge_log_id}")
        return ChargeLog.from_dict(log_data)

    def get_charger_status(
        self,
        *,
        connector_id: str | None = None,
        evse_id: str | None = None,
    ) -> ChargerStatus:
        """Fetch live connector status combined with any matching active charging session."""
        connector = self._resolve_connector(connector_id=connector_id, evse_id=evse_id)
        active_sessions = self.get_active_sessions()
        matched_session = next(
            (s for s in active_sessions if self._session_matches_connector(s, connector)),
            None,
        )
        return ChargerStatus(connector=connector, active_session=matched_session)

    # ------------------------------------------------------------------
    # Payment cards / tags
    # ------------------------------------------------------------------

    def get_available_cards(
        self,
        connector_id: str,
        *,
        include_expired: bool = False,
    ) -> list[PaymentCard]:
        """List payment cards available to start charging on the given connector."""
        data = self._execute(
            queries.AVAILABLE_CARDS_FOR_CHARGING,
            {"connectorId": connector_id},
            operation_name="availableCardsForCharging",
            auth=AuthScope.USER,
        )
        raw_cards = data.get("availableCardsForChargingProcess") or []
        cards = [PaymentCard.from_dict(item) for item in raw_cards if item]
        if include_expired:
            return cards
        return [card for card in cards if card.is_active]

    def get_cards(self) -> list[PaymentCard]:
        """List all payment cards/contracts associated with the user account."""
        data = self._execute(queries.LOAD_CARDS, operation_name="loadCards", auth=AuthScope.USER)
        paged = data.get("cardsPaged") or {}
        raw_cards = paged.get("data") or []
        return [PaymentCard.from_dict(item) for item in raw_cards if item]

    # ------------------------------------------------------------------
    # Start & stop charging
    # ------------------------------------------------------------------

    def attempt_start_charging(self, connector_id: str, tag_id: str) -> RemoteStartAttempt:
        """Initiate an asynchronous remote start attempt on a connector."""
        data = self._execute(
            queries.ATTEMPT_START_CHARGING,
            {"input": {"connectorId": connector_id, "tagId": tag_id}},
            operation_name="attemptStartCharging",
            auth=AuthScope.USER,
        )
        attempt_data = data.get("attemptRemoteStart")
        if not attempt_data:
            raise ChargingStartError("Remote start attempt returned an empty response.")
        return RemoteStartAttempt.from_dict(attempt_data)

    def get_start_attempt_status(self, attempt_id: str) -> RemoteStartAttempt:
        """Poll the status of a previously initiated remote start attempt."""
        data = self._execute(
            queries.ATTEMPT_START_CHARGING_STATUS,
            {"id": attempt_id},
            operation_name="attemptStartChargingStatus",
            auth=AuthScope.USER,
        )
        status_data = data.get("remoteStartAttemptStatus")
        if not status_data:
            raise ChargingStartError(f"Remote start attempt not found: {attempt_id}")
        return RemoteStartAttempt.from_dict(status_data)

    def start_charging(
        self,
        *,
        connector_id: str | None = None,
        evse_id: str | None = None,
        tag_id: str | None = None,
        wait: bool = True,
        poll_interval: float = 2.0,
        timeout: float = 60.0,
    ) -> ChargeLog | RemoteStartAttempt:
        """Start charging on a known connector/EVSE-ID and optionally wait until started."""
        resolved_connector_id = connector_id
        if resolved_connector_id is None:
            if evse_id is None:
                raise ValueError("Either connector_id or evse_id must be provided.")
            resolved_connector_id = self.get_connector_by_evse_id(evse_id).id

        resolved_tag_id = tag_id or self._pick_default_tag_id(resolved_connector_id)
        attempt = self.attempt_start_charging(resolved_connector_id, resolved_tag_id)
        if attempt.is_failure:
            raise ChargingStartError(
                attempt.failure_reason or f"Remote start failed with status {attempt.status}",
                status=attempt.status,
                failure_reason=attempt.failure_reason,
            )

        if not wait:
            return attempt

        deadline = time.monotonic() + timeout
        charge_log_id = attempt.charge_log_id

        while not (attempt.status == "charge_log_attached" and charge_log_id):
            if time.monotonic() >= deadline:
                raise ChargingTimeoutError(
                    "Timed out waiting for remote start attempt to attach a charge log.",
                    status=attempt.status,
                    failure_reason=attempt.failure_reason,
                )
            time.sleep(poll_interval)
            attempt = self.get_start_attempt_status(attempt.id)
            if attempt.is_failure:
                raise ChargingStartError(
                    attempt.failure_reason or f"Remote start failed with status {attempt.status}",
                    status=attempt.status,
                    failure_reason=attempt.failure_reason,
                )
            charge_log_id = attempt.charge_log_id

        while True:
            charge_log = self.get_charge_log(charge_log_id)
            if charge_log.status == "started":
                return charge_log
            if time.monotonic() >= deadline:
                raise ChargingTimeoutError(
                    f"Timed out waiting for charge log {charge_log_id} to reach 'started' "
                    f"(last status: {charge_log.status}).",
                    status=charge_log.status,
                )
            time.sleep(poll_interval)

    def remote_start_direct(self, connector_id: str, tag_id: str) -> RemoteStartResult:
        """Legacy synchronous remoteStart mutation using AuthorizationType.AUTO."""
        data = self._execute(
            queries.START_CHARGING,
            {
                "auth": {"identifier": tag_id, "type": "AUTO"},
                "connector": connector_id,
            },
            operation_name="startCharging",
            auth=AuthScope.USER,
        )
        result_data = data.get("remoteStart")
        if not result_data:
            raise ChargingStartError("remoteStart returned an empty response.")
        return RemoteStartResult.from_dict(result_data)

    def stop_charging(self, charge_log_id: str) -> RemoteStopResult:
        """Stop an active charging session using its ChargeLog ID."""
        data = self._execute(
            queries.STOP_CHARGING,
            {"transactionID": charge_log_id},
            operation_name="stopCharging",
            auth=AuthScope.USER,
        )
        stop_data = data.get("remoteStop")
        if not stop_data:
            raise ChargingStopError(f"remoteStop returned an empty response for {charge_log_id}.")
        return RemoteStopResult.from_dict(stop_data)

    def stop_charger(
        self,
        *,
        connector_id: str | None = None,
        evse_id: str | None = None,
    ) -> list[RemoteStopResult]:
        """Stop active session(s) for a specific charger, or all active sessions if omitted."""
        target_connector: Connector | None = None
        if connector_id is not None or evse_id is not None:
            target_connector = self._resolve_connector(connector_id=connector_id, evse_id=evse_id)

        sessions = self.get_active_sessions()
        if target_connector is not None:
            sessions = [
                s for s in sessions if self._session_matches_connector(s, target_connector)
            ]

        if not sessions:
            raise ChargingStopError("No matching active charging session found to stop.")

        return [self.stop_charging(session.id) for session in sessions]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolve_connector(
        self,
        *,
        connector_id: str | None = None,
        evse_id: str | None = None,
    ) -> Connector:
        if connector_id is not None:
            return self.get_connector(connector_id)
        if evse_id is not None:
            return self.get_connector_by_evse_id(evse_id)
        raise ValueError("Either connector_id or evse_id must be provided.")

    def _pick_default_tag_id(self, connector_id: str) -> str:
        cards = self.get_available_cards(connector_id)
        if not cards:
            raise ChargingStartError(
                f"No active payment cards available for connector {connector_id}."
            )
        non_preauth = [card for card in cards if not card.preauth_required]
        if not non_preauth:
            raise ChargingStartError(
                "Only pre-authorization payment cards are available for this connector; "
                "pass tag_id explicitly or complete pre-authorization."
            )
        return non_preauth[0].tag_id

    @staticmethod
    def _session_matches_connector(session: ChargeLog, connector: Connector) -> bool:
        if session.connector is None:
            return False
        if session.connector.id == connector.id:
            return True
        if connector.evse_id and session.connector.evse_id:
            return session.connector.evse_id == connector.evse_id
        return False
