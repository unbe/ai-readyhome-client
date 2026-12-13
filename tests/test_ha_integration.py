from __future__ import annotations

import asyncio
import sys
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

_STUB_MODULES: dict[str, types.ModuleType] = {}
_PREV_MODULES: dict[str, types.ModuleType | None] = {}


def _install_ha_stubs() -> None:
    """Install minimal Home Assistant & voluptuous stubs for unit testing."""
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)

    def make_mod(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        _STUB_MODULES[name] = mod
        return mod

    # voluptuous stub
    vol = make_mod("voluptuous")

    class _Marker:
        def __init__(self, key: str, default: Any = None) -> None:
            self.schema = key
            self.default = default

    vol.Schema = lambda s: s
    vol.Required = lambda k, default=None: _Marker(k, default)
    vol.All = lambda *args: args
    vol.Coerce = lambda t: t
    vol.Range = lambda **kwargs: kwargs

    # homeassistant stubs
    ha = make_mod("homeassistant")
    ha_const = make_mod("homeassistant.const")

    class Platform:
        SENSOR = "sensor"

    ha_const.Platform = Platform

    ha_core = make_mod("homeassistant.core")

    class HomeAssistant:
        def __init__(self) -> None:
            self._storage: dict[str, Any] = {}

        async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
            return func(*args)

    ha_core.HomeAssistant = HomeAssistant
    ha_core.callback = lambda fn: fn

    ha_config_entries = make_mod("homeassistant.config_entries")

    class ConfigEntry:
        def __class_getitem__(cls, item: Any) -> type[ConfigEntry]:
            return cls

    class ConfigFlow:
        def __init_subclass__(cls, *, domain: str | None = None, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

    class OptionsFlow:
        config_entry: Any

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

    ha_config_entries.ConfigEntry = ConfigEntry
    ha_config_entries.ConfigFlow = ConfigFlow
    ha_config_entries.ConfigFlowResult = dict
    ha_config_entries.OptionsFlow = OptionsFlow

    ha_helpers = make_mod("homeassistant.helpers")
    ha_uc = make_mod("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data: Any = None
            self.last_update_success = True

        def __class_getitem__(cls, item: Any) -> type[DataUpdateCoordinator]:
            return cls

    class CoordinatorEntity:
        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        def __class_getitem__(cls, item: Any) -> type[CoordinatorEntity]:
            return cls

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

    ha_uc.UpdateFailed = UpdateFailed
    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator
    ha_uc.CoordinatorEntity = CoordinatorEntity

    ha_dr = make_mod("homeassistant.helpers.device_registry")

    class DeviceInfo(dict):
        pass

    class DeviceEntry:
        pass

    ha_dr.DeviceInfo = DeviceInfo
    ha_dr.DeviceEntry = DeviceEntry
    ha_dr.async_get = lambda hass: MagicMock()
    ha_dr.async_entries_for_config_entry = lambda reg, entry_id: []

    ha_er = make_mod("homeassistant.helpers.entity_registry")
    ha_er.async_get = lambda hass: MagicMock()
    ha_er.async_entries_for_config_entry = lambda reg, entry_id: []

    ha_ep = make_mod("homeassistant.helpers.entity_platform")
    ha_ep.AddEntitiesCallback = Any

    ha_storage = make_mod("homeassistant.helpers.storage")

    class Store:
        def __init__(self, hass: Any, version: int, key: str) -> None:
            self.hass = hass
            self.version = version
            self.key = key

        def __class_getitem__(cls, item: Any) -> type[Store]:
            return cls

        async def async_load(self) -> Any:
            return self.hass._storage.get(self.key)

        async def async_save(self, data: Any) -> None:
            self.hass._storage[self.key] = data

    ha_storage.Store = Store

    ha_selector = make_mod("homeassistant.helpers.selector")

    class TextSelectorConfig:
        def __init__(self, *, multiple: bool = False, multiline: bool = False) -> None:
            self.multiple = multiple
            self.multiline = multiline

    class TextSelector:
        def __init__(self, config: TextSelectorConfig | None = None) -> None:
            self.config = config or TextSelectorConfig()

    ha_selector.TextSelector = TextSelector
    ha_selector.TextSelectorConfig = TextSelectorConfig

    ha_comp = make_mod("homeassistant.components")
    ha_sensor = make_mod("homeassistant.components.sensor")

    class SensorDeviceClass:
        ENUM = "enum"

    class SensorEntity:
        pass

    ha_sensor.SensorDeviceClass = SensorDeviceClass
    ha_sensor.SensorEntity = SensorEntity

    for mod_name, mod in _STUB_MODULES.items():
        _PREV_MODULES[mod_name] = sys.modules.get(mod_name)
        sys.modules[mod_name] = mod


def _uninstall_ha_stubs() -> None:
    for mod_name in list(_STUB_MODULES):
        prev = _PREV_MODULES.get(mod_name)
        if prev is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = prev
    for mod_name in list(sys.modules):
        if mod_name.startswith("custom_components"):
            sys.modules.pop(mod_name, None)
    _STUB_MODULES.clear()
    _PREV_MODULES.clear()


def setUpModule() -> None:
    _install_ha_stubs()


def tearDownModule() -> None:
    _uninstall_ha_stubs()


class TestHomeAssistantIntegration(unittest.TestCase):
    def test_manifest_and_constants(self) -> None:
        import json

        from custom_components.readyhome.const import (
            CONNECTOR_STATUS_OPTIONS,
            DEFAULT_SCAN_INTERVAL,
            DOMAIN,
            MIN_SCAN_INTERVAL,
            PLATFORMS,
        )

        manifest_path = (
            Path(__file__).resolve().parent.parent
            / "custom_components"
            / "readyhome"
            / "manifest.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], DOMAIN)
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["iot_class"], "cloud_polling")
        self.assertEqual(manifest["documentation"], "https://github.com/unbe/ai-readyhome-client")
        self.assertEqual(manifest["requirements"], ["requests>=2.28"])

        hacs_path = Path(__file__).resolve().parent.parent / "hacs.json"
        hacs = json.loads(hacs_path.read_text(encoding="utf-8"))
        self.assertEqual(hacs["name"], manifest["name"])
        self.assertFalse(hacs["content_in_root"])
        self.assertTrue(hacs["render_readme"])

        ha_dir = Path(__file__).resolve().parent.parent / "custom_components" / "readyhome"
        for icon_rel in (
            "brand/icon.png",
            "brand/icon@2x.png",
            "brand/logo.png",
            "brand/logo@2x.png",
        ):
            icon_path = ha_dir / icon_rel
            self.assertTrue(icon_path.exists(), f"Missing {icon_rel}")
            self.assertEqual(icon_path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

        def _png_size(path: Path) -> tuple[int, int]:
            raw = path.read_bytes()
            return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")

        iw, ih = _png_size(ha_dir / "brand/icon.png")
        lw, lh = _png_size(ha_dir / "brand/logo.png")
        self.assertEqual(iw, ih)
        self.assertGreater(lw, lh)
        self.assertEqual(PLATFORMS, ["sensor"])
        self.assertEqual(DEFAULT_SCAN_INTERVAL, 120)
        self.assertEqual(MIN_SCAN_INTERVAL, 10)
        self.assertIn("Available", CONNECTOR_STATUS_OPTIONS)

    def test_vendored_pyreadyhome_is_in_sync(self) -> None:
        root = Path(__file__).resolve().parent.parent
        src_dir = root / "pyreadyhome"
        vendor_dir = root / "custom_components" / "readyhome" / "_vendor" / "pyreadyhome"
        vendored_files = sorted(p.name for p in vendor_dir.glob("*.py"))
        self.assertIn("client.py", vendored_files)
        for name in vendored_files:
            self.assertEqual(
                (vendor_dir / name).read_text(encoding="utf-8"),
                (src_dir / name).read_text(encoding="utf-8"),
                f"Vendored file {name} is out of sync with pyreadyhome/{name}",
            )

    def test_parse_and_resolve_connectors(self) -> None:
        from custom_components.readyhome._vendor.pyreadyhome.models import ChargingPoint, Connector
        from custom_components.readyhome.config_flow import (
            parse_connector_inputs,
            resolve_connectors,
        )

        parsed = parse_connector_inputs(
            "https://qr.wwz.ch/CH*WWZ*E1001,\nCH*WWZ*E1002; uuid-123\nCH*WWZ*E1002"
        )
        self.assertEqual(
            parsed,
            ["https://qr.wwz.ch/CH*WWZ*E1001", "CH*WWZ*E1002", "uuid-123"],
        )

        sibling_c1 = Connector(id="conn-1", label="1", evse_id="CH*WWZ*E1001", status="Available")
        sibling_c1b = Connector(id="conn-1b", label="2", evse_id="CH*WWZ*E1002", status="Occupied")
        c1 = Connector(
            id="conn-1",
            label="1",
            evse_id="CH*WWZ*E1001",
            status="Available",
            cp=ChargingPoint(
                id="cp-1",
                public_name="Garage 1",
                connectors=(sibling_c1, sibling_c1b),
            ),
        )
        c2 = Connector(id="uuid-123", label="2", evse_id=None, status="Occupied")

        with patch("custom_components.readyhome.config_flow.ReadyHomeClient") as mock_cls:
            client = mock_cls.return_value.__enter__.return_value
            client.anon_session_token = "anon-s"
            client.anon_refresh_token = "anon-r"
            client.get_connector_by_evse_id.return_value = c1
            client.get_connector.return_value = c2

            resolved, new_sess, new_ref = resolve_connectors(
                ["https://qr.wwz.ch/CH*WWZ*E1001", "CH*WWZ*E1002", "uuid-123"],
                anon_session_token="prev-s",
                anon_refresh_token="prev-r",
            )

        mock_cls.assert_called_once_with(anon_session_token="prev-s", anon_refresh_token="prev-r")
        client.get_connector_by_evse_id.assert_called_once_with("https://qr.wwz.ch/CH*WWZ*E1001")
        client.get_connector.assert_called_once_with("uuid-123")
        self.assertEqual((new_sess, new_ref), ("anon-s", "anon-r"))
        self.assertEqual(
            resolved,
            [
                {
                    "id": "conn-1",
                    "evse_id": "CH*WWZ*E1001",
                    "label": "1",
                    "cp_id": "cp-1",
                    "cp_name": "Garage 1",
                },
                {
                    "id": "conn-1b",
                    "evse_id": "CH*WWZ*E1002",
                    "label": "2",
                    "cp_id": "cp-1",
                    "cp_name": "Garage 1",
                },
                {
                    "id": "uuid-123",
                    "evse_id": None,
                    "label": "2",
                    "cp_id": None,
                    "cp_name": None,
                },
            ],
        )

    def test_config_flow_and_options_flow(self) -> None:
        from homeassistant.core import HomeAssistant
        from custom_components.readyhome._vendor.pyreadyhome.exceptions import (
            ConnectorNotFoundError,
            ReadyHomeError,
        )
        from custom_components.readyhome.config_flow import (
            ReadyHomeConfigFlow,
            parse_connector_inputs,
        )
        from custom_components.readyhome.const import CONF_CONNECTORS, CONF_SCAN_INTERVAL

        flow = ReadyHomeConfigFlow()
        flow.hass = HomeAssistant()

        parsed_list = parse_connector_inputs(
            ["https://qr.wwz.ch/CH*WWZ*E1001", "CH*WWZ*E1002, uuid-123", "CH*WWZ*E1002"]
        )
        self.assertEqual(
            parsed_list,
            ["https://qr.wwz.ch/CH*WWZ*E1001", "CH*WWZ*E1002", "uuid-123"],
        )

        res_initial = asyncio.run(flow.async_step_user(None))
        self.assertEqual(res_initial["type"], "form")
        self.assertEqual(res_initial["step_id"], "user")

        res_empty = asyncio.run(flow.async_step_user({CONF_CONNECTORS: [], CONF_SCAN_INTERVAL: 60}))
        self.assertEqual(res_empty["errors"], {"base": "no_connectors"})

        with patch(
            "custom_components.readyhome.config_flow.resolve_connectors",
            side_effect=ConnectorNotFoundError("missing"),
        ):
            res_missing = asyncio.run(
                flow.async_step_user({CONF_CONNECTORS: ["CH*WWZ*E999"], CONF_SCAN_INTERVAL: 60})
            )
        self.assertEqual(res_missing["errors"], {"base": "connector_not_found"})

        with patch(
            "custom_components.readyhome.config_flow.resolve_connectors",
            side_effect=ReadyHomeError("network"),
        ):
            res_err = asyncio.run(
                flow.async_step_user({CONF_CONNECTORS: ["CH*WWZ*E1001"], CONF_SCAN_INTERVAL: 60})
            )
        self.assertEqual(res_err["errors"], {"base": "cannot_connect"})

        resolved = [
            {
                "id": "conn-1",
                "evse_id": "CH*WWZ*E1001",
                "label": "1",
                "cp_id": "cp-1",
                "cp_name": "Garage 1",
            }
        ]
        with patch(
            "custom_components.readyhome.config_flow.resolve_connectors",
            return_value=(resolved, "anon-sess", "anon-ref"),
        ):
            res_ok = asyncio.run(
                flow.async_step_user({CONF_CONNECTORS: ["CH*WWZ*E1001"], CONF_SCAN_INTERVAL: 30})
            )
        self.assertEqual(res_ok["type"], "create_entry")
        self.assertEqual(res_ok["title"], "CH*WWZ*E1001")
        self.assertEqual(
            res_ok["data"],
            {CONF_CONNECTORS: resolved, CONF_SCAN_INTERVAL: 30},
        )
        self.assertEqual(
            flow.hass._storage["readyhome.anon_tokens"],
            {"anon_session_token": "anon-sess", "anon_refresh_token": "anon-ref"},
        )

        # Options flow
        entry = MagicMock()
        entry.data = {CONF_CONNECTORS: resolved, CONF_SCAN_INTERVAL: 30}
        entry.options = {}
        opt_flow = ReadyHomeConfigFlow.async_get_options_flow(entry)
        opt_flow.config_entry = entry
        opt_flow.hass = flow.hass

        opt_form = asyncio.run(opt_flow.async_step_init(None))
        self.assertEqual(opt_form["type"], "form")
        self.assertEqual(opt_form["step_id"], "init")
        conn_marker = next(iter(opt_form["data_schema"]))
        self.assertEqual(conn_marker.default, ["CH*WWZ*E1001"])

        with patch(
            "custom_components.readyhome.config_flow.resolve_connectors",
            return_value=(resolved, "anon-sess", "anon-ref"),
        ) as mock_resolve:
            opt_ok = asyncio.run(
                opt_flow.async_step_init({CONF_CONNECTORS: ["CH*WWZ*E1001"], CONF_SCAN_INTERVAL: 45})
            )
        self.assertEqual(opt_ok["type"], "create_entry")
        self.assertEqual(opt_ok["data"][CONF_SCAN_INTERVAL], 45)
        self.assertEqual(mock_resolve.call_args.kwargs["anon_session_token"], "anon-sess")
        self.assertEqual(mock_resolve.call_args.kwargs["anon_refresh_token"], "anon-ref")

    def test_coordinator_polling_and_error_handling(self) -> None:
        from homeassistant.core import HomeAssistant
        from homeassistant.helpers.update_coordinator import UpdateFailed
        from custom_components.readyhome._vendor.pyreadyhome.exceptions import ReadyHomeError
        from custom_components.readyhome._vendor.pyreadyhome.models import Connector
        from custom_components.readyhome.coordinator import ReadyHomeDataUpdateCoordinator

        client = MagicMock()
        c1 = Connector(id="conn-1", evse_id="CH*WWZ*E1001", status="Available")
        c2 = Connector(id="conn-2", evse_id=None, status="Occupied")
        client.get_connectors_batch.return_value = {"conn-1": c1, "conn-2": c2}

        coordinator = ReadyHomeDataUpdateCoordinator(
            HomeAssistant(),
            client=client,
            connectors=[
                {"id": "conn-1", "evse_id": "CH*WWZ*E1001"},
                {"id": "conn-2", "evse_id": None},
            ],
            scan_interval=120,
        )

        data = asyncio.run(coordinator._async_update_data())
        self.assertEqual(data, {"conn-1": c1, "conn-2": c2})
        client.get_connectors_batch.assert_called_once_with(
            connector_ids=["conn-2"],
            evse_ids=["CH*WWZ*E1001"],
        )

        client.get_connectors_batch.side_effect = ReadyHomeError("boom")
        with self.assertRaises(UpdateFailed):
            asyncio.run(coordinator._async_update_data())

    def test_sensor_entity_and_setup_unload(self) -> None:
        from homeassistant.core import HomeAssistant
        from custom_components.readyhome._vendor.pyreadyhome.models import (
            ChargingPoint,
            Connector,
            ConnectorType,
        )
        from custom_components.readyhome import async_setup_entry, async_unload_entry
        from custom_components.readyhome.const import CONF_CONNECTORS, CONF_SCAN_INTERVAL
        from custom_components.readyhome.sensor import (
            ReadyHomeConnectorStatusSensor,
            async_setup_entry as sensor_setup_entry,
        )

        c1 = Connector(
            id="conn-1",
            label="A",
            evse_id="CH*WWZ*E1001",
            status="Available",
            sort_order=1,
            connector_type=ConnectorType(plug_type="TYPE_2", max_power_rating=22.0),
            cp=ChargingPoint(
                id="cp-1",
                public_name="Garage 1",
                address="Industriestrasse 5",
                city="Steinhausen",
                access_type="INTERNAL",
            ),
        )
        c2 = Connector(id="conn-2", status="Occupied")

        connectors_cfg = [
            {
                "id": "conn-1",
                "evse_id": "CH*WWZ*E1001",
                "label": "A",
                "cp_id": "cp-1",
                "cp_name": "Garage 1",
            },
            {
                "id": "conn-2",
                "evse_id": None,
                "label": None,
                "cp_id": None,
                "cp_name": None,
            },
        ]

        coordinator = MagicMock()
        coordinator.last_update_success = True
        coordinator.data = {"conn-1": c1, "conn-2": c2}

        entry = MagicMock()
        entry.entry_id = "entry-1"
        entry.data = {CONF_CONNECTORS: connectors_cfg, CONF_SCAN_INTERVAL: 60}
        entry.options = {}
        entry.runtime_data = coordinator

        added: list[ReadyHomeConnectorStatusSensor] = []
        asyncio.run(sensor_setup_entry(HomeAssistant(), entry, added.extend))
        self.assertEqual(len(added), 2)

        s1, s2 = added
        self.assertEqual(s1._attr_unique_id, "connector_conn-1_status")
        self.assertEqual(s1._attr_name, "Connector A status")
        self.assertEqual(s1._attr_device_info["identifiers"], {("readyhome", "cp-1")})
        self.assertTrue(s1.available)
        self.assertEqual(s1.native_value, "Available")
        self.assertEqual(
            s1.extra_state_attributes,
            {
                "connector_id": "conn-1",
                "evse_id": "CH*WWZ*E1001",
                "label": "A",
                "sort_order": 1,
                "plug_type": "TYPE_2",
                "max_power_rating_kw": 22.0,
                "cp_id": "cp-1",
                "cp_name": "Garage 1",
                "address": "Industriestrasse 5",
                "city": "Steinhausen",
                "access_type": "INTERNAL",
            },
        )

        self.assertEqual(s2._attr_unique_id, "connector_conn-2_status")
        self.assertEqual(s2._attr_name, "Status")
        self.assertEqual(s2._attr_device_info["identifiers"], {("readyhome", "conn-2")})
        self.assertEqual(s2.native_value, "Occupied")

        coordinator.last_update_success = False
        self.assertFalse(s1.available)

        # Component async_setup_entry & async_unload_entry (reuses stored anon tokens)
        hass = HomeAssistant()
        hass._storage["readyhome.anon_tokens"] = {
            "anon_session_token": "stored-anon-s",
            "anon_refresh_token": "stored-anon-r",
        }
        hass.config_entries = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        with (
            patch("custom_components.readyhome.ReadyHomeClient") as mock_client_cls,
            patch(
                "custom_components.readyhome.ReadyHomeDataUpdateCoordinator"
            ) as mock_coord_cls,
        ):
            coord_inst = mock_coord_cls.return_value
            coord_inst.async_config_entry_first_refresh = AsyncMock()

            setup_ok = asyncio.run(async_setup_entry(hass, entry))
            self.assertTrue(setup_ok)
            mock_client_cls.assert_called_once_with(
                anon_session_token="stored-anon-s",
                anon_refresh_token="stored-anon-r",
            )
            self.assertIs(entry.runtime_data, coord_inst)
            coord_inst.async_config_entry_first_refresh.assert_awaited_once()
            hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
                entry, ["sensor"]
            )
            entry.async_on_unload.assert_any_call(mock_client_cls.return_value.close)

            unload_ok = asyncio.run(async_unload_entry(hass, entry))
            self.assertTrue(unload_ok)
            hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, ["sensor"])

    def test_coordinator_deduplicates_sibling_connectors_and_persists_tokens(self) -> None:
        from homeassistant.core import HomeAssistant
        from custom_components.readyhome._vendor.pyreadyhome.models import ChargingPoint, Connector
        from custom_components.readyhome.coordinator import ReadyHomeDataUpdateCoordinator

        hass = HomeAssistant()
        sib_a = Connector(id="conn-1", label="1", evse_id="CH*WWZ*E1001", status="Available")
        sib_b = Connector(id="conn-2", label="2", evse_id="CH*WWZ*E1002", status="Occupied")
        cp = ChargingPoint(id="cp-1", public_name="Garage 1", connectors=(sib_a, sib_b))
        c1 = Connector(
            id="conn-1",
            label="1",
            evse_id="CH*WWZ*E1001",
            status="Available",
            cp=cp,
        )

        client = MagicMock()
        client.anon_session_token = None
        client.anon_refresh_token = None

        def fake_fetch(*, connector_ids: Any = (), evse_ids: Any = ()) -> dict[str, Connector]:
            client.anon_session_token = "new-anon-s"
            client.anon_refresh_token = "new-anon-r"
            return {"conn-1": c1, "conn-2": Connector(id="conn-2", label="2", evse_id="CH*WWZ*E1002", status="Occupied", cp=cp)}

        client.get_connectors_batch.side_effect = fake_fetch

        coordinator = ReadyHomeDataUpdateCoordinator(
            hass,
            client=client,
            connectors=[
                {"id": "conn-1", "evse_id": "CH*WWZ*E1001", "cp_id": "cp-1"},
                {"id": "conn-2", "evse_id": "CH*WWZ*E1002", "cp_id": "cp-1"},
            ],
            scan_interval=120,
        )
        data = asyncio.run(coordinator._async_update_data())
        client.get_connectors_batch.assert_called_once_with(
            connector_ids=[],
            evse_ids=["CH*WWZ*E1001"],
        )
        self.assertEqual(data["conn-1"].status, "Available")
        self.assertEqual(data["conn-2"].status, "Occupied")
        self.assertEqual(data["conn-2"].cp, cp)
        self.assertEqual(
            hass._storage["readyhome.anon_tokens"],
            {"anon_session_token": "new-anon-s", "anon_refresh_token": "new-anon-r"},
        )

    def test_cleanup_stale_registry_entries_and_device_removal(self) -> None:
        from homeassistant.core import HomeAssistant
        from custom_components.readyhome import (
            _cleanup_stale_registry_entries,
            async_remove_config_entry_device,
        )
        from custom_components.readyhome.const import CONF_CONNECTORS

        hass = HomeAssistant()
        entry = MagicMock()
        entry.entry_id = "entry-1"
        connectors = [{"id": "conn-1", "cp_id": "cp-1"}]
        entry.data = {CONF_CONNECTORS: connectors}
        entry.options = {}

        active_entity = MagicMock(entity_id="sensor.active", unique_id="connector_conn-1_status")
        stale_entity = MagicMock(entity_id="sensor.stale", unique_id="connector_old_status")
        active_device = MagicMock(id="dev-active", identifiers={("readyhome", "cp-1")})
        stale_device = MagicMock(id="dev-stale", identifiers={("readyhome", "cp-old")})

        entity_reg = MagicMock()
        device_reg = MagicMock()

        with (
            patch("custom_components.readyhome.er.async_get", return_value=entity_reg),
            patch(
                "custom_components.readyhome.er.async_entries_for_config_entry",
                return_value=[active_entity, stale_entity],
            ),
            patch("custom_components.readyhome.dr.async_get", return_value=device_reg),
            patch(
                "custom_components.readyhome.dr.async_entries_for_config_entry",
                return_value=[active_device, stale_device],
            ),
        ):
            _cleanup_stale_registry_entries(hass, entry, connectors)

        entity_reg.async_remove.assert_called_once_with("sensor.stale")
        device_reg.async_update_device.assert_called_once_with(
            "dev-stale",
            remove_config_entry_id="entry-1",
        )

        self.assertFalse(asyncio.run(async_remove_config_entry_device(hass, entry, active_device)))
        self.assertTrue(asyncio.run(async_remove_config_entry_device(hass, entry, stale_device)))


if __name__ == "__main__":
    unittest.main()
