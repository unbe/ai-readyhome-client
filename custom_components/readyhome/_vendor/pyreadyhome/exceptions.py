"""Custom exceptions for the pyreadyhome client."""

from __future__ import annotations

from typing import Any


class ReadyHomeError(Exception):
    """Base exception for all readyhome+ client errors."""


class GraphQLError(ReadyHomeError):
    """Raised when the GraphQL API returns one or more errors."""

    def __init__(self, message: str, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.errors: list[dict[str, Any]] = errors or []


class AuthenticationError(ReadyHomeError):
    """Raised when login, token refresh, or session authentication fails."""


class EmailConfirmationRequiredError(AuthenticationError):
    """Raised when the account requires email confirmation before login."""


class ConnectorNotFoundError(ReadyHomeError):
    """Raised when a requested connector or EVSE-ID cannot be found."""


class ChargingStartError(ReadyHomeError):
    """Raised when starting a charging session fails."""

    def __init__(
        self,
        message: str,
        *,
        status: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.failure_reason = failure_reason


class ChargingTimeoutError(ChargingStartError):
    """Raised when polling for a charging session start times out."""


class ChargingStopError(ReadyHomeError):
    """Raised when stopping a charging session fails."""
