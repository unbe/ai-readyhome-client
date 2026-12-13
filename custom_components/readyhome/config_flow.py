"""Config flow for the WWZ readyhome+ integration."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Any

import requests
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:
    from homeassistant.data_entry_flow import FlowResult as ConfigFlowResult  # type: ignore[assignment]
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig

from ._vendor.pyreadyhome import (
    Connector,
    ConnectorNotFoundError,
    ReadyHomeClient,
    ReadyHomeError,
    extract_evse_id,
    normalize_evse_id,
)

from .const import (
    CONF_CONNECTORS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .token_store import async_load_anon_tokens, async_save_anon_tokens, client_anon_tokens

_LOGGER = logging.getLogger(__name__)


def parse_connector_inputs(raw: str | Sequence[str]) -> list[str]:
    """Normalize a list or delimited string of connector identifiers."""
    raw_items = [raw] if isinstance(raw, str) else list(raw)
    items: list[str] = []
    seen: set[str] = set()
    for entry in raw_items:
        for part in re.split(r"[\s,;]+", str(entry).strip()):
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


def resolve_connectors(
    items: list[str],
    *,
    anon_session_token: str | None = None,
    anon_refresh_token: str | None = None,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    """Validate and resolve connector IDs/EVSE-IDs/QR URLs via anonymous API access."""
    resolved: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    cached_by_key: dict[str, Connector] = {}

    with ReadyHomeClient(
        anon_session_token=anon_session_token,
        anon_refresh_token=anon_refresh_token,
    ) as client:
        for item in items:
            is_evse = extract_evse_id(item) is not None
            lookup_key = normalize_evse_id(item) if is_evse else item
            connector = cached_by_key.get(lookup_key)
            if connector is None:
                if is_evse:
                    connector = client.get_connector_by_evse_id(item)
                else:
                    connector = client.get_connector(item)

                if connector.cp and connector.cp.connectors:
                    cp_name = connector.cp.public_name or connector.cp.label
                    for sibling in connector.cp.connectors:
                        cached_by_key[sibling.id] = sibling
                        if sibling.evse_id:
                            cached_by_key[sibling.evse_id] = sibling
                        if sibling.id == connector.id and connector.cp:
                            cached_by_key[connector.id] = connector
                        elif cp_name and sibling.cp is None:
                            from dataclasses import replace

                            cached_by_key[sibling.id] = replace(sibling, cp=connector.cp)
                            if sibling.evse_id:
                                cached_by_key[sibling.evse_id] = cached_by_key[sibling.id]

            if connector.id not in seen_ids:
                seen_ids.add(connector.id)
                resolved.append(_connector_record(connector))

        new_sess, new_ref = client_anon_tokens(client)
    return resolved, new_sess, new_ref


async def _async_resolve_with_store(
    hass: Any,
    items: list[str],
) -> list[dict[str, Any]]:
    anon_sess, anon_ref = await async_load_anon_tokens(hass)
    connectors, new_sess, new_ref = await hass.async_add_executor_job(
        lambda: resolve_connectors(
            items,
            anon_session_token=anon_sess,
            anon_refresh_token=anon_ref,
        )
    )
    if (new_sess, new_ref) != (anon_sess, anon_ref):
        await async_save_anon_tokens(hass, new_sess, new_ref)
    return connectors


def _build_schema(
    default_connectors: list[str] | None = None,
    default_interval: int = DEFAULT_SCAN_INTERVAL,
) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_CONNECTORS,
                default=default_connectors or [],
            ): TextSelector(TextSelectorConfig(multiple=True)),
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
            items = parse_connector_inputs(user_input.get(CONF_CONNECTORS, []))
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            if not items:
                errors["base"] = "no_connectors"
            else:
                try:
                    connectors = await _async_resolve_with_store(self.hass, items)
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

        default_connectors = (
            parse_connector_inputs(user_input.get(CONF_CONNECTORS, [])) if user_input else []
        )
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
            items = parse_connector_inputs(user_input.get(CONF_CONNECTORS, []))
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, current_interval))
            if not items:
                errors["base"] = "no_connectors"
            else:
                try:
                    connectors = await _async_resolve_with_store(self.hass, items)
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
            parse_connector_inputs(user_input.get(CONF_CONNECTORS, []))
            if user_input is not None
            else [c.get("evse_id") or c["id"] for c in current_connectors]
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
