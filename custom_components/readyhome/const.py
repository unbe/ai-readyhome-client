"""Constants for the WWZ readyhome+ Home Assistant integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "readyhome"

CONF_CONNECTORS = "connectors"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 3600

CONNECTOR_STATUS_OPTIONS = [
    "Available",
    "Occupied",
    "Faulted",
    "Unavailable",
]

PLATFORMS: list[Platform] = [Platform.SENSOR]
