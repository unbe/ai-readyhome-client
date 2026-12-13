"""The WWZ readyhome+ integration."""

from __future__ import annotations

from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from ._vendor.pyreadyhome import ReadyHomeClient
from .const import CONF_CONNECTORS, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, PLATFORMS
from .coordinator import ReadyHomeDataUpdateCoordinator
from .token_store import async_load_anon_tokens

ReadyHomeConfigEntry: TypeAlias = ConfigEntry[ReadyHomeDataUpdateCoordinator]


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

    entry.runtime_data = coordinator
    entry.async_on_unload(client.close)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ReadyHomeConfigEntry) -> bool:
    """Unload a WWZ readyhome+ config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
