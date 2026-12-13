"""DataUpdateCoordinator for WWZ readyhome+ connector status polling."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

import requests

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ._vendor.pyreadyhome import Connector, ReadyHomeClient, ReadyHomeError

from .const import DOMAIN
from .token_store import async_save_anon_tokens, client_anon_tokens

_LOGGER = logging.getLogger(__name__)


class ReadyHomeDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Connector]]):
    """Coordinator that polls live status for configured connectors."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: ReadyHomeClient,
        connectors: list[dict[str, Any]],
        scan_interval: int,
    ) -> None:
        self.client = client
        self.connectors = connectors
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

    def _fetch_connectors(self) -> dict[str, Connector]:
        evse_ids: list[str] = []
        connector_ids: list[str] = []
        seen_cp_ids: set[str] = set()

        for item in self.connectors:
            cp_id = item.get("cp_id")
            evse_id = item.get("evse_id")
            if evse_id:
                if cp_id and cp_id in seen_cp_ids:
                    continue
                if cp_id:
                    seen_cp_ids.add(cp_id)
                evse_ids.append(evse_id)
            else:
                connector_ids.append(item["id"])

        return self.client.get_connectors_batch(
            connector_ids=connector_ids,
            evse_ids=evse_ids,
        )

    async def _async_update_data(self) -> dict[str, Connector]:
        """Fetch updated status for all configured connectors."""
        tokens_before = client_anon_tokens(self.client)
        try:
            data = await self.hass.async_add_executor_job(self._fetch_connectors)
        except (ReadyHomeError, requests.RequestException) as exc:
            raise UpdateFailed(f"Error fetching readyhome+ connector status: {exc}") from exc
        finally:
            tokens_after = client_anon_tokens(self.client)
            if tokens_after != tokens_before:
                await async_save_anon_tokens(self.hass, *tokens_after)
        return data
