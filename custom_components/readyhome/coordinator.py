"""DataUpdateCoordinator for WWZ readyhome+ connector status polling."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import logging
from typing import Any

import requests

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from pyreadyhome import Connector, ReadyHomeClient, ReadyHomeError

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
        results: dict[str, Connector] = {}
        for item in self.connectors:
            connector_id = item["id"]
            if connector_id in results:
                continue

            evse_id = item.get("evse_id")
            if evse_id:
                connector = self.client.get_connector_by_evse_id(evse_id)
            else:
                connector = self.client.get_connector(connector_id)

            results[connector.id] = connector
            if connector.cp and connector.cp.connectors:
                for sibling in connector.cp.connectors:
                    if sibling.id not in results:
                        results[sibling.id] = replace(sibling, cp=connector.cp)
        return results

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
