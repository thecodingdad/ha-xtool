"""The xTool P2S (MXP) on V1 firmware, as a real P2S behaves.

Built from what a P2S on firmware 40.22.009.2020.01.ht5 answered (see
p2s_capture.py): it serves the P2's REST API, so it runs on the P2 path,
and it reports a coolant warning that Studio's error table has no code for.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.rest import XTOOL_P2, XTOOL_P2S
from custom_components.xtool.protocols.rest.coordinator import P2Coordinator
from custom_components.xtool.protocols.rest.p2 import P2Protocol

from ..conftest import build_coordinator
from .p2s_capture import COOLANT_LOW, GET_REPLIES, POST_REPLIES, FakeP2S

LOW = {"code": None, "message": "Water tank temperature too low", "level": "warnning"}


def test_runs_on_the_p2_path() -> None:
    assert XTOOL_P2S.protocol_class is P2Protocol
    assert XTOOL_P2S.coordinator_class is P2Coordinator
    assert XTOOL_P2S.camera_names == XTOOL_P2.camera_names
    assert XTOOL_P2S.camera_calibrations == XTOOL_P2.camera_calibrations


async def _poll() -> tuple[XtoolDeviceState, FakeP2S]:
    laser = FakeP2S()
    proto = P2Protocol("192.0.2.10")
    proto._get_json = laser.get_json
    proto._post_json = laser.post_json
    state = XtoolDeviceState()
    await proto.poll_state(state)
    return state, laser


async def test_poll_reads_the_coolant_warning() -> None:
    state, laser = await _poll()
    # Every read the P2 path makes is one the P2S answered
    assert set(laser.reads) <= set(GET_REPLIES) | set(POST_REPLIES)
    assert state.status == "idle"
    assert state.water_temperature == pytest.approx(10.94, abs=0.01)
    assert [{k: a[k] for k in LOW} for a in state.active_alarms] == [LOW]


async def test_alarm_is_on_with_the_warning(
    hass: HomeAssistant, config_entry: MockConfigEntry,
) -> None:
    state, _ = await _poll()
    coordinator = build_coordinator(hass, XTOOL_P2S)
    coordinator.data = state
    alarm = next(e for e in coordinator.build_binary_sensors() if e.translation_key == "alarm")
    assert alarm.is_on
    assert alarm.extra_state_attributes["alarms"] == [LOW]


def test_the_pushed_warning_is_an_error_event() -> None:
    proto = P2Protocol("192.0.2.10")
    proto.handle_push(dict(COOLANT_LOW))
    assert proto.take_push_events() == [("error", "water_cooling", LOW)]
