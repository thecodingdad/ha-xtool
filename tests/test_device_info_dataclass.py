"""Device infos are passed on without unpacking them.

Home Assistant 2026.12 makes ``DeviceInfo`` a dataclass: unpacking one
with ``**`` logs a deprecation warning there and stops working in
2027.12. The tests run on an older Home Assistant, where ``DeviceInfo``
is a TypedDict, so ``DataclassDeviceInfo`` stands in for the dataclass:
like Home Assistant 2026.12 it objects when the integration unpacks it,
and Home Assistant's own code still reads it as a mapping.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .common import COMPONENT
from .conftest import SERIAL, build_coordinator
from .models.s1_capture import SERIAL as S1_SERIAL, FakeS1

DOMAIN = "xtool"


class DataclassDeviceInfo:
    """Stand-in for Home Assistant 2026.12's ``DeviceInfo`` dataclass."""

    # A field of the dataclass; _via_device_info reads the annotations
    via_device_id: str

    def __init__(self, **fields: Any) -> None:
        self._fields = fields

    def as_dict(self) -> dict[str, Any]:
        return dict(self._fields)

    def keys(self) -> Any:
        # ``**info`` calls keys() from the frame that unpacks it
        caller = Path(sys._getframe(1).f_code.co_filename).resolve()
        assert not caller.is_relative_to(COMPONENT.resolve()), (
            f"{caller.name} unpacks a DeviceInfo"
        )
        return self._fields.keys()

    def __getitem__(self, key: str) -> Any:
        return self._fields[key]

    def __contains__(self, key: object) -> bool:
        return key in self._fields

    def __iter__(self) -> Any:
        return iter(self._fields)

    def __len__(self) -> int:
        return len(self._fields)

    def get(self, key: str, default: Any = None) -> Any:
        return self._fields.get(key, default)


async def test_laser_device_is_registered_without_unpacking(hass: HomeAssistant) -> None:
    from custom_components.xtool import entity
    from custom_components.xtool.protocols import DEVICE_MODELS

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=S1_SERIAL, title="xTool S1",
        data={"host": "192.0.2.60", "serial_number": S1_SERIAL, "device_name": "xTool S1",
              "firmware_version": "V40.32.015.2025.01 B10", "laser_power_watts": 2,
              "model_key": "S1_V1", "pairing_token": ""},
    )
    entry.add_to_hass(hass)
    with (
        patch.object(DEVICE_MODELS["S1_V1"], "protocol_class", FakeS1),
        patch.object(entity, "DeviceInfo", DataclassDeviceInfo),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        device = dr.async_get(hass).async_get(entry.runtime_data.laser_device_id)
        assert device.identifiers == {(DOMAIN, S1_SERIAL)}
        assert device.name == "xTool S1"
        assert await hass.config_entries.async_unload(entry.entry_id)


def test_camera_device_links_to_the_laser_without_unpacking(hass: HomeAssistant) -> None:
    from custom_components.xtool.protocols import DEVICE_MODELS
    from custom_components.xtool.protocols.accessories import entities as accessories
    from custom_components.xtool.protocols.ws_v2 import entities as ws_v2

    model = next(
        m for m in DEVICE_MODELS.values()
        if m.model_id == "F2UltraUV" and m.protocol_version == "V2"
    )
    coordinator = build_coordinator(hass, model)
    coordinator.laser_device_id = "laser-registry-id"
    with (
        patch.object(ws_v2, "DeviceInfo", DataclassDeviceInfo),
        patch.object(accessories, "DeviceInfo", DataclassDeviceInfo),
    ):
        camera = next(c for c in coordinator.build_cameras() if c._camera_name == "main")
        info = camera.device_info
    assert info["identifiers"] == {(DOMAIN, f"{SERIAL}:camera_main")}
    assert info["via_device_id"] == "laser-registry-id"


def test_accessory_device_links_to_the_laser_without_unpacking() -> None:
    from custom_components.xtool.protocols.accessories import entities as accessories
    from custom_components.xtool.protocols.accessories.fire_extinguisher import (
        FIRE_EXTINGUISHER_V1_5,
    )
    from custom_components.xtool.protocols.base import AccessoryState

    coordinator = SimpleNamespace(
        serial_number="laser-serial",
        laser_device_id="laser-registry-id",
        model=SimpleNamespace(model_id="S1"),
        enable_firmware_updates=False,
        data=SimpleNamespace(connected_accessories={
            "FireExtinguisherV1_5:slot4": AccessoryState(
                type_id="FireExtinguisherV1_5", sn="slot4",
                fields={"version": "V40.203.002.3224.01B01"},
            ),
        }),
    )
    with patch.object(accessories, "DeviceInfo", DataclassDeviceInfo):
        sensor = accessories._AccessorySensor(
            coordinator, FIRE_EXTINGUISHER_V1_5, "slot4",
            FIRE_EXTINGUISHER_V1_5.entities[0],
        )
        info = sensor.device_info
    assert info["identifiers"] == {(DOMAIN, "laser-serial:FireExtinguisherV1_5:slot4")}
    assert info["via_device_id"] == "laser-registry-id"
