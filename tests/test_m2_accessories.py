"""The M2's accessories, read from its own list.

An M2 on firmware 40.141.015 with a Fire Safety Set 2 answers
``/v1/platform/accessories/list`` as ``LIST`` below (serial redacted; the
entries not connected left out but one): each entry carries the
accessory's last report as ``common_status``, and the accessory's own
report arrives as the ``/v1/project/accessory/message`` push. So nothing
is passed to the accessory.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.components.update import UpdateEntity
from homeassistant.core import HomeAssistant

from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.accessories.entities import build_accessory_entities
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2.protocol_m2 import M2WSV2Protocol

from .conftest import build_coordinator

M2 = DEVICE_MODELS["M2_V2"]
FIRE_BOX_SERIAL = "MXAM000000000000H0000A0"
NO_VERSION = {"app_version": "", "boot_version": "", "hard_version": ""}
LIST = [
    {"bootloader_status": False, "common_status": "", "dev_id": 71, "name": "", "status": True,
     "version": {"app_version": "00.000.000.0000.00", "boot_version": "00.200.000.0000.00", "hard_version": ""}},
    {"bootloader_status": False, "common_status": "", "dev_id": 69, "name": "", "status": False,
     "version": NO_VERSION},
    {"bootloader_status": False, "dev_id": 82, "name": "", "status": True,
     "common_status": f'M9033 A40.223.004.5222.01.B02 J0 S0 G2 T297 W1060 E:"{FIRE_BOX_SERIAL}"',
     "version": {"app_version": "40.223.004.5222.01.B02", "boot_version": "40.223.002.5222.00.B01",
                 "hard_version": ""}},
]


async def _polled(hass: HomeAssistant, listed: list) -> tuple:
    coordinator = build_coordinator(hass, M2)
    coordinator.protocol.platform_accessories = AsyncMock(return_value=listed)
    coordinator.protocol.accessory_command = AsyncMock()
    state = XtoolDeviceState()
    await coordinator._poll_platform_accessories(state)
    return coordinator, state


async def test_the_fire_safety_set_from_the_list(hass: HomeAssistant, config_entry) -> None:
    coordinator, state = await _polled(hass, LIST)
    assert list(state.connected_accessories) == [f"SafetyFireBoxPro:{FIRE_BOX_SERIAL}"]
    fields = state.connected_accessories[f"SafetyFireBoxPro:{FIRE_BOX_SERIAL}"].fields
    assert {key: fields[key] for key in ("cylinder_installed", "gas_level", "gas_remaining", "spraying", "gas_low")} == {
        "cylinder_installed": True, "gas_level": 2, "gas_remaining": 297, "spraying": False, "gas_low": False,
    }
    assert fields["version"] == "40.223.004.5222.01.B02"
    # Nothing is passed to the accessory
    coordinator.protocol.accessory_command.assert_not_awaited()


async def test_an_accessory_without_a_report_yet_is_left_out(hass: HomeAssistant, config_entry) -> None:
    listed = [{**LIST[2], "common_status": ""}]
    coordinator, state = await _polled(hass, listed)
    assert state.connected_accessories == {}
    coordinator.protocol.accessory_command.assert_not_awaited()


async def test_its_own_report_shows_at_once(hass: HomeAssistant, config_entry) -> None:
    coordinator, state = await _polled(hass, LIST)
    m2 = M2WSV2Protocol("192.0.2.20")
    m2._dispatch_push({
        "type": "request", "method": "REPORT",
        "data": {"/v1/project/accessory/message": {
            "dev_id": 82,
            "message": f'M9033 A40.223.004.5222.01.B02 J1 S8 G1 T100 W900 E:"{FIRE_BOX_SERIAL}"',
        }},
    })
    assert len(m2.pending_accessory_messages) == 1
    coordinator._merge_platform_accessory_messages(state, m2.pending_accessory_messages)
    fields = state.connected_accessories[f"SafetyFireBoxPro:{FIRE_BOX_SERIAL}"].fields
    assert (fields["spraying"], fields["gas_low"], fields["gas_level"], fields["gas_remaining"]) == (True, True, 1, 100)


async def test_its_entities_only_read(hass: HomeAssistant, config_entry) -> None:
    coordinator, state = await _polled(hass, LIST)
    coordinator.data = state
    accessory = state.connected_accessories[f"SafetyFireBoxPro:{FIRE_BOX_SERIAL}"]
    entities = build_accessory_entities(coordinator, accessory)
    # Version, serial and the seven readings of _FIRE_BOX_ENTITIES
    assert len(entities) == 9
    # No firmware update: that would be passed to the accessory
    assert not any(isinstance(e, UpdateEntity) for e in entities)


def test_only_the_m2_reads_the_list_alone() -> None:
    assert [key for key, model in DEVICE_MODELS.items() if model.has_listed_accessories] == ["M2_V2"]
    assert not M2.has_platform_accessories
