"""Typed data models for readyhome+ GraphQL responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _extract_simple_status(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("simple")
    if isinstance(value, str):
        return value
    return None


def _parse_optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _parse_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class SessionTokens:
    """Authentication token pair returned by initSession / renewSession."""

    session_token: str
    refresh_token: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionTokens:
        return cls(
            session_token=data["sessionToken"],
            refresh_token=data["refreshToken"],
        )


@dataclass(frozen=True)
class ConnectorType:
    """Hardware and plug metadata for a connector."""

    id: str | None = None
    label: str | None = None
    charge_point_type: str | None = None
    max_power_rating: float | None = None
    plug_type: str | None = None
    standard: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ConnectorType | None:
        if not data:
            return None
        return cls(
            id=data.get("id"),
            label=data.get("label"),
            charge_point_type=data.get("chargePointType"),
            max_power_rating=data.get("maxPowerRating"),
            plug_type=data.get("plugType"),
            standard=data.get("standard"),
        )


@dataclass(frozen=True)
class ChargingPoint:
    """Charging point (station) metadata."""

    id: str
    label: str | None = None
    public_name: str | None = None
    address: str | None = None
    zip_code: str | None = None
    city: str | None = None
    country: str | None = None
    status: str | None = None
    access_type: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    connectors: tuple[Connector, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChargingPoint:
        raw_connectors = data.get("connectors") or []
        return cls(
            id=data["id"],
            label=data.get("label"),
            public_name=data.get("publicName"),
            address=data.get("address"),
            zip_code=data.get("zip"),
            city=data.get("city"),
            country=data.get("country"),
            status=_extract_simple_status(data.get("status")),
            access_type=data.get("accessType"),
            latitude=_parse_optional_float(data.get("latitude")),
            longitude=_parse_optional_float(data.get("longitude")),
            connectors=tuple(Connector.from_dict(item) for item in raw_connectors if item),
        )


@dataclass(frozen=True)
class Connector:
    """Charging connector metadata and live status."""

    id: str
    label: str | None = None
    evse_id: str | None = None
    status: str | None = None
    connector_type: ConnectorType | None = None
    sort_order: int | None = None
    cp: ChargingPoint | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Connector:
        cp_data = data.get("cp")
        return cls(
            id=data["id"],
            label=data.get("label"),
            evse_id=data.get("evseId"),
            status=_extract_simple_status(data.get("status")),
            connector_type=ConnectorType.from_dict(data.get("connectorType")),
            sort_order=_parse_optional_int(data.get("sortOrder")),
            cp=ChargingPoint.from_dict(cp_data) if cp_data else None,
        )


@dataclass(frozen=True)
class CurrencyAmount:
    """Monetary amount with ISO currency code."""

    amount: float
    currency: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> CurrencyAmount | None:
        if not data or data.get("amount") is None:
            return None
        currency_info = data.get("currency")
        currency = currency_info.get("isoCode") if isinstance(currency_info, dict) else None
        return cls(amount=float(data["amount"]), currency=currency)


@dataclass(frozen=True)
class ChargingRate:
    """Rate description attached to a payment card/contract."""

    short_description: str | None = None
    description: str | None = None
    preauth_amount: CurrencyAmount | None = None
    available_preauth_amounts: tuple[CurrencyAmount, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ChargingRate | None:
        if not data:
            return None
        raw_amounts = data.get("availablePreauthAmounts") or []
        parsed_amounts = tuple(
            amt
            for item in raw_amounts
            if (amt := CurrencyAmount.from_dict(item)) is not None
        )
        return cls(
            short_description=data.get("shortDescription") or data.get("name"),
            description=data.get("description"),
            preauth_amount=CurrencyAmount.from_dict(data.get("preauthAmount")),
            available_preauth_amounts=parsed_amounts,
        )


@dataclass(frozen=True)
class PaymentCard:
    """Payment card / RFID / virtual contract medium used for starting sessions."""

    id: str
    tag_id: str
    number: str | None = None
    label: str | None = None
    expiry_date: str | None = None
    preauth_required: bool = False
    card_type: str | None = None
    status: str | None = None
    rate: ChargingRate | None = None
    deactivation_reason: str | None = None

    @property
    def is_active(self) -> bool:
        """Return True if the card status is active (or unspecified) and not expired."""
        if self.status is not None and self.status.lower() != "active":
            return False
        if self.expiry_date:
            try:
                normalized = self.expiry_date.replace("Z", "+00:00")
                expires_at = datetime.fromisoformat(normalized)
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at <= datetime.now(timezone.utc):
                    return False
            except ValueError:
                pass
        return True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PaymentCard:
        return cls(
            id=data["id"],
            tag_id=data["tagId"],
            number=data.get("number"),
            label=data.get("label"),
            expiry_date=data.get("expiryDate"),
            preauth_required=bool(data.get("preauthRequired", False)),
            card_type=data.get("type"),
            status=data.get("status"),
            rate=ChargingRate.from_dict(data.get("rate")),
            deactivation_reason=data.get("deactivationReason"),
        )


@dataclass(frozen=True)
class ChargeLog:
    """Active or historical charging session log."""

    id: str
    status: str | None = None
    session_id: str | None = None
    connector: Connector | None = None
    date_start: str | None = None
    date_end: str | None = None
    energy_consumption: float | None = None
    gross_amount: float | None = None
    currency: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChargeLog:
        cost = data.get("cost") or {}
        connector_data = data.get("connector")
        energy = data.get("energyConsumption")
        gross = cost.get("grossAmount") if isinstance(cost, dict) else None
        return cls(
            id=data["id"],
            status=data.get("status"),
            session_id=data.get("sessionId"),
            connector=Connector.from_dict(connector_data) if connector_data else None,
            date_start=data.get("dateStart"),
            date_end=data.get("dateEnd"),
            energy_consumption=float(energy) if energy is not None else None,
            gross_amount=float(gross) if gross is not None else None,
            currency=cost.get("currency") if isinstance(cost, dict) else None,
        )


@dataclass(frozen=True)
class RemoteStartAttempt:
    """Status of an asynchronous remote start attempt."""

    id: str
    status: str | None = None
    connector_id: str | None = None
    charge_log_id: str | None = None
    is_failure: bool = False
    failure_reason: str | None = None
    last_sent_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoteStartAttempt:
        return cls(
            id=data["id"],
            status=data.get("status"),
            connector_id=data.get("connectorId"),
            charge_log_id=data.get("chargeLogId"),
            is_failure=bool(data.get("isFailure", False)),
            failure_reason=data.get("failureReason"),
            last_sent_at=data.get("lastSentAt"),
        )


@dataclass(frozen=True)
class RemoteStartResult:
    """Result from legacy synchronous remoteStart mutation."""

    id: str | None = None
    status: str | None = None
    code: str | None = None
    message: str | None = None
    session: str | None = None
    transaction: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoteStartResult:
        return cls(
            id=data.get("id"),
            status=data.get("status"),
            code=data.get("code"),
            message=data.get("message"),
            session=data.get("session"),
            transaction=data.get("transaction"),
        )


@dataclass(frozen=True)
class RemoteStopResult:
    """Result from remoteStop mutation."""

    status: str | None = None
    message: str | None = None
    code: str | None = None
    title: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RemoteStopResult:
        return cls(
            status=data.get("status"),
            message=data.get("message"),
            code=data.get("code"),
            title=data.get("title"),
        )


@dataclass(frozen=True)
class ChargerStatus:
    """Combined connector status and matching active session (if any)."""

    connector: Connector
    active_session: ChargeLog | None = None

    @property
    def is_charging(self) -> bool:
        return self.active_session is not None

    @property
    def connector_status(self) -> str | None:
        return self.connector.status

    @property
    def energy_consumption(self) -> float | None:
        return self.active_session.energy_consumption if self.active_session else None
