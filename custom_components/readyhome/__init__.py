"""The WWZ readyhome+ integration."""

from __future__ import annotations

from typing import Any, TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from ._vendor.pyreadyhome import ReadyHomeClient
from .const import CONF_CONNECTORS, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN, PLATFORMS
from .coordinator import ReadyHomeDataUpdateCoordinator
from .token_store import async_load_anon_tokens

ReadyHomeConfigEntry: TypeAlias = ConfigEntry[ReadyHomeDataUpdateCoordinator]


def _active_device_identifiers(connectors: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {
        (DOMAIN, c["cp_id"]) if c.get("cp_id") else (DOMAIN, c["id"])
        for c in connectors
    }


def _cleanup_stale_registry_entries(
    hass: HomeAssistant,
    entry: ReadyHomeConfigEntry,
    connectors: list[dict[str, Any]],
) -> None:
    """Remove entities and devices for connectors no longer in the config entry."""
    active_unique_ids = {f"connector_{c['id']}_status" for c in connectors}
    entity_reg = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(entity_reg, entry.entry_id):
        if entity_entry.unique_id not in active_unique_ids:
            entity_reg.async_remove(entity_entry.entity_id)

    active_devices = _active_device_identifiers(connectors)
    device_reg = dr.async_get(hass)
    for device_entry in dr.async_entries_for_config_entry(device_reg, entry.entry_id):
        if not any(ident in active_devices for ident in device_entry.identifiers):
            device_reg.async_update_device(
                device_entry.id,
                remove_config_entry_id=entry.entry_id,
            )


async def _async_update_listener(hass: HomeAssistant, entry: ReadyHomeConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ReadyHomeConfigEntry) -> bool:
    """Set up WWZ readyhome+ connector monitoring from a config entry."""
    connectors = entry.options.get(CONF_CONNECTORS, entry.data[CONF_CONNECTORS])
    scan_interval = entry.options.get(
        CONF_SCAN_INTERVAL,
        entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
    )
    anon_session_token, anon_refresh_token = await async_load_anon_tokens(hass)

    client = ReadyHomeClient(
        anon_session_token=anon_session_token,
        anon_refresh_token=anon_refresh_token,
    )
    coordinator = ReadyHomeDataUpdateCoordinator(
        hass,
        client=client,
        connectors=connectors,
        scan_interval=scan_interval,
    )
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await hass.async_add_executor_job(client.close)
        raise

    _cleanup_stale_registry_entries(hass, entry, connectors)

    entry.runtime_data = coordinator
    entry.async_on_unload(client.close)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ReadyHomeConfigEntry) -> bool:
    """Unload a WWZ readyhome+ config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    entry: ReadyHomeConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Allow removing devices that are no longer part of the configured connectors."""
    connectors = entry.options.get(CONF_CONNECTORS, entry.data.get(CONF_CONNECTORS, []))
    active_devices = _active_device_identifiers(connectors)
    return not any(ident in active_devices for ident in device_entry.identifiers)
