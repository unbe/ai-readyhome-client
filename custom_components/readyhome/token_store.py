"""Persistent storage helper for anonymous readyhome+ session tokens."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ._vendor.pyreadyhome import ReadyHomeClient

from .const import STORAGE_KEY, STORAGE_VERSION


def _get_store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, STORAGE_KEY)


async def async_load_anon_tokens(hass: HomeAssistant) -> tuple[str | None, str | None]:
    """Load persisted anonymous session and refresh tokens from Home Assistant storage."""
    data = await _get_store(hass).async_load()
    if not isinstance(data, dict):
        return None, None
    return data.get("anon_session_token"), data.get("anon_refresh_token")


async def async_save_anon_tokens(
    hass: HomeAssistant,
    anon_session_token: str | None,
    anon_refresh_token: str | None,
) -> None:
    """Persist anonymous session and refresh tokens to Home Assistant storage."""
    if not anon_session_token and not anon_refresh_token:
        return
    await _get_store(hass).async_save(
        {
            "anon_session_token": anon_session_token,
            "anon_refresh_token": anon_refresh_token,
        }
    )


def client_anon_tokens(client: ReadyHomeClient) -> tuple[str | None, str | None]:
    """Return the current anonymous token pair from a ReadyHomeClient."""
    return client.anon_session_token, client.anon_refresh_token
