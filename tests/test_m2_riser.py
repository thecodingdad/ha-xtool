"""The M2's riser: fitted, its door, its baseplate.

An M2 on firmware 40.141.015 with the riser answers
``/v1/project/peripheral/pallet`` as ``CLOSED`` below. Opening the door
turned ``raiseKit_door_state`` false (seen in the GET only, no push);
taking the baseplate out turned ``raiseKit_pallet_state`` false, and
pushed that one key.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant

from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2.protocol_m2 import M2WSV2Protocol

from .conftest import build_coordinator

M2 = DEVICE_MODELS["M2_V2"]
PALLET_URL = "/v1/project/peripheral/pallet"
CLOSED = {
    "raiseKit_connected": True, "raiseKit_door_state": True, "raiseKit_pallet_state": True,
    "raiseKit_placed_state": True, "state": True,
}
RISER = {"riser_base", "riser_door", "riser_baseplate"}


class _M2(M2WSV2Protocol):
    def __init__(self, pallet: Any) -> None:
        super().__init__("192.0.2.20")
        self.set_model(M2)
        self._connected = True
        self.replies: dict[str, Any] = {PALLET_URL: pallet}

    async def request(self, url, method="GET", params=None, data=None, timeout=10.0, **_):
        return self.replies.get(url, {})


async def _polled(m2: _M2) -> tuple:
    state = XtoolDeviceState()
    await m2.poll_state(state)
    return state.riser_connected, state.riser_door_open, state.riser_baseplate


async def test_the_riser_closed_and_its_door_open() -> None:
    m2 = _M2(CLOSED)
    assert await _polled(m2) == (True, False, True)
    # The door has no push: read again with the next poll
    m2.replies[PALLET_URL] = {**CLOSED, "raiseKit_door_state": False}
    assert await _polled(m2) == (True, True, True)


async def test_the_baseplate_taken_out_is_pushed() -> None:
    m2 = _M2(CLOSED)
    await _polled(m2)
    m2._dispatch_push({"type": "request", "method": "REPORT", "data": {PALLET_URL: {"raiseKit_pallet_state": False}}})
    state = XtoolDeviceState()
    m2._apply_latest_to_state(state)
    assert (state.riser_connected, state.riser_door_open, state.riser_baseplate) == (True, False, False)


async def test_without_a_riser_door_and_baseplate_are_unknown() -> None:
    m2 = _M2(CLOSED)
    await _polled(m2)
    m2.replies[PALLET_URL] = {**CLOSED, "raiseKit_connected": False}
    assert await _polled(m2) == (False, None, None)


def test_only_the_m2_has_the_riser_sensors(hass: HomeAssistant, config_entry) -> None:
    for key, model in DEVICE_MODELS.items():
        sensors = {s.translation_key: s for s in build_coordinator(hass, model).build_binary_sensors()}
        assert (RISER & set(sensors)) == (RISER if model.has_riser else set()), key
    assert M2.has_riser
    m2 = {s.translation_key: s for s in build_coordinator(hass, M2).build_binary_sensors()}
    assert m2["riser_door"].device_class == BinarySensorDeviceClass.DOOR
