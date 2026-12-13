"""Python client for the WWZ readyhome+ EV charging app."""

from ._version import __version__
from .client import AuthScope, ReadyHomeClient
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
    ChargingRate,
    Connector,
    ConnectorType,
    CurrencyAmount,
    PaymentCard,
    RemoteStartAttempt,
    RemoteStartResult,
    RemoteStopResult,
    SessionTokens,
)
from .qr import extract_evse_id, normalize_evse_id

__all__ = [
    "__version__",
    "AuthScope",
    "AuthenticationError",
    "ChargeLog",
    "ChargerStatus",
    "ChargingPoint",
    "ChargingRate",
    "ChargingStartError",
    "ChargingStopError",
    "ChargingTimeoutError",
    "Connector",
    "ConnectorNotFoundError",
    "ConnectorType",
    "CurrencyAmount",
    "EmailConfirmationRequiredError",
    "GraphQLError",
    "PaymentCard",
    "ReadyHomeClient",
    "ReadyHomeError",
    "RemoteStartAttempt",
    "RemoteStartResult",
    "RemoteStopResult",
    "SessionTokens",
    "extract_evse_id",
    "normalize_evse_id",
]
