"""Sensor platform for WWZ readyhome+ connector status monitoring."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ._vendor.pyreadyhome import Connector

from . import ReadyHomeConfigEntry
from .const import CONF_CONNECTORS, CONNECTOR_STATUS_OPTIONS, DOMAIN
from .coordinator import ReadyHomeDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ReadyHomeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up WWZ readyhome+ connector status sensors."""
    coordinator = entry.runtime_data
    connectors = entry.options.get(CONF_CONNECTORS, entry.data[CONF_CONNECTORS])
    async_add_entities(
        ReadyHomeConnectorStatusSensor(coordinator, item) for item in connectors
    )


class ReadyHomeConnectorStatusSensor(
    CoordinatorEntity[ReadyHomeDataUpdateCoordinator], SensorEntity
):
    """Sensor reporting the live status of a WWZ readyhome+ connector."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = CONNECTOR_STATUS_OPTIONS
    _attr_icon = "mdi:ev-station"

    def __init__(
        self,
        coordinator: ReadyHomeDataUpdateCoordinator,
        connector_config: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._connector_id: str = connector_config["id"]
        self._connector_config = connector_config
        self._attr_unique_id = f"connector_{self._connector_id}_status"

        cp_id = connector_config.get("cp_id")
        cp_name = connector_config.get("cp_name")
        evse_id = connector_config.get("evse_id")
        label = connector_config.get("label")

        if cp_id:
            self._attr_name = f"Connector {label or evse_id or self._connector_id} status"
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, cp_id)},
                name=cp_name or cp_id,
                manufacturer="WWZ / has.to.be",
                model="be.ENERGISED Charging Point",
            )
        else:
            self._attr_name = "Status"
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, self._connector_id)},
                name=evse_id or label or self._connector_id,
                manufacturer="WWZ / has.to.be",
                model="be.ENERGISED Connector",
            )

    @property
    def _connector(self) -> Connector | None:
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self._connector_id)

    @property
    def available(self) -> bool:
        return super().available and self._connector is not None

    @property
    def native_value(self) -> str | None:
        connector = self._connector
        return connector.status if connector else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        connector = self._connector
        attrs: dict[str, Any] = {"connector_id": self._connector_id}
        if not connector:
            return attrs

        if connector.evse_id:
            attrs["evse_id"] = connector.evse_id
        if connector.label:
            attrs["label"] = connector.label
        if connector.sort_order is not None:
            attrs["sort_order"] = connector.sort_order
        if connector.connector_type:
            if connector.connector_type.plug_type:
                attrs["plug_type"] = connector.connector_type.plug_type
            if connector.connector_type.max_power_rating is not None:
                attrs["max_power_rating_kw"] = connector.connector_type.max_power_rating
        if connector.cp:
            attrs["cp_id"] = connector.cp.id
            cp_name = connector.cp.public_name or connector.cp.label
            if cp_name:
                attrs["cp_name"] = cp_name
            if connector.cp.address:
                attrs["address"] = connector.cp.address
            if connector.cp.city:
                attrs["city"] = connector.cp.city
            if connector.cp.access_type:
                attrs["access_type"] = connector.cp.access_type
        return attrs
