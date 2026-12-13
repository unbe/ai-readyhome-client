"""Config flow for the WWZ readyhome+ integration."""

from __future__ import annotations

import logging
import re
from typing import Any

import requests
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from pyreadyhome import (
    Connector,
    ConnectorNotFoundError,
    ReadyHomeClient,
    ReadyHomeError,
    extract_evse_id,
)

from .const import (
    CONF_CONNECTORS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


def parse_connector_inputs(raw: str) -> list[str]:
    """Split comma-, semicolon-, or newline-separated connector identifiers."""
    items: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[\s,;]+", raw.strip()):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            items.append(cleaned)
    return items


def _connector_record(connector: Connector) -> dict[str, Any]:
    cp = connector.cp
    return {
        "id": connector.id,
        "evse_id": connector.evse_id,
        "label": connector.label,
        "cp_id": cp.id if cp else None,
        "cp_name": (cp.public_name or cp.label) if cp else None,
    }


def resolve_connectors(items: list[str]) -> list[dict[str, Any]]:
    """Validate and resolve connector IDs/EVSE-IDs/QR URLs via anonymous API access."""
    resolved: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with ReadyHomeClient() as client:
        for item in items:
            if extract_evse_id(item) is not None:
                connector = client.get_connector_by_evse_id(item)
            else:
                connector = client.get_connector(item)
            if connector.id not in seen_ids:
                seen_ids.add(connector.id)
                resolved.append(_connector_record(connector))
    return resolved


def _build_schema(default_connectors: str = "", default_interval: int = DEFAULT_SCAN_INTERVAL) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_CONNECTORS, default=default_connectors): str,
            vol.Required(CONF_SCAN_INTERVAL, default=default_interval): vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
            ),
        }
    )


class ReadyHomeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for WWZ readyhome+ connector monitoring."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            items = parse_connector_inputs(user_input.get(CONF_CONNECTORS, ""))
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            if not items:
                errors["base"] = "no_connectors"
            else:
                try:
                    connectors = await self.hass.async_add_executor_job(resolve_connectors, items)
                except ConnectorNotFoundError:
                    errors["base"] = "connector_not_found"
                except (ReadyHomeError, requests.RequestException):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error validating readyhome+ connectors")
                    errors["base"] = "unknown"
                else:
                    title = ", ".join(
                        c.get("evse_id") or c.get("label") or c["id"] for c in connectors[:2]
                    )
                    if len(connectors) > 2:
                        title = f"{title} (+{len(connectors) - 2})"
                    return self.async_create_entry(
                        title=title or "WWZ readyhome+",
                        data={
                            CONF_CONNECTORS: connectors,
                            CONF_SCAN_INTERVAL: scan_interval,
                        },
                    )

        default_connectors = user_input.get(CONF_CONNECTORS, "") if user_input else ""
        default_interval = (
            user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            if user_input
            else DEFAULT_SCAN_INTERVAL
        )
        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema(default_connectors, default_interval),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ReadyHomeOptionsFlow:
        """Return the options flow handler."""
        return ReadyHomeOptionsFlow()


class ReadyHomeOptionsFlow(OptionsFlow):
    """Handle options updates for WWZ readyhome+ connectors."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the monitored connectors and polling interval."""
        errors: dict[str, str] = {}
        current_connectors = self.config_entry.options.get(
            CONF_CONNECTORS, self.config_entry.data.get(CONF_CONNECTORS, [])
        )
        current_interval = self.config_entry.options.get(
            CONF_SCAN_INTERVAL,
            self.config_entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )

        if user_input is not None:
            items = parse_connector_inputs(user_input.get(CONF_CONNECTORS, ""))
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, current_interval))
            if not items:
                errors["base"] = "no_connectors"
            else:
                try:
                    connectors = await self.hass.async_add_executor_job(resolve_connectors, items)
                except ConnectorNotFoundError:
                    errors["base"] = "connector_not_found"
                except (ReadyHomeError, requests.RequestException):
                    errors["base"] = "cannot_connect"
                except Exception:
                    _LOGGER.exception("Unexpected error updating readyhome+ connectors")
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(
                        title="",
                        data={
                            CONF_CONNECTORS: connectors,
                            CONF_SCAN_INTERVAL: scan_interval,
                        },
                    )

        default_connectors = (
            user_input.get(CONF_CONNECTORS, "")
            if user_input is not None
            else "\n".join(c.get("evse_id") or c["id"] for c in current_connectors)
        )
        default_interval = (
            user_input.get(CONF_SCAN_INTERVAL, current_interval)
            if user_input is not None
            else current_interval
        )
        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(default_connectors, default_interval),
            errors=errors,
        )
