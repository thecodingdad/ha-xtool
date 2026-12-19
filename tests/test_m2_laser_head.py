"""The M2's fitted head: its type and its own runtime.

An M2 on firmware 40.141.015 answers ``/v1/project/laser-head/info`` (the
route of Studio's ``HEAD_CHANGE``) with the head's ``type`` and ``workTime``;
``HEAD`` below is that answer, the serial number redacted. The statistics'
``totalTime`` is the machine's working time, not the head's.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2.protocol_m2 import M2WSV2Protocol

from .conftest import build_coordinator

M2 = DEVICE_MODELS["M2_V2"]
HEAD_URL = "/v1/project/laser-head/info"
HEAD = {
    "cleanTime": 0, "crosswiseVibration": True, "direction": "vertical", "manufacture": "TO",
    "offsetCalibrationKx": 0.0, "offsetCalibrationKy": 0.0,
    "offsetCalibrationNx": 0.0, "offsetCalibrationNy": 0.0,
    "sn": "MLMP00000LPT000000H00000B", "timeRecordCrosswise": 5466, "timeRecordVibration": 22,
    "touchCleanTime": 0, "type": "LASER_BLUE_20W", "typeId": 21, "verticalVibration": True,
    "workTime": 15973,
}


class _M2(M2WSV2Protocol):
    def __init__(self) -> None:
        super().__init__("192.0.2.20")
        self.set_model(M2)
        self._connected = True
        self.replies: dict[str, Any] = {}
        self.sent: list[tuple[str, str]] = []

    async def request(self, url, method="GET", params=None, data=None, timeout=10.0, **_):
        self.sent.append((method, url))
        return self.replies.get(url, {})


async def test_the_head_is_read_with_the_slow_poll() -> None:
    m2 = _M2()
    m2.replies[HEAD_URL] = HEAD
    m2.replies["/v1/project/process/statistics"] = {"singleTime": "1003", "totalTime": "16164", "count": "27"}
    state = XtoolDeviceState()
    await m2.poll_state(state)
    assert state.print_tool_type == "LASER_BLUE_20W"
    # The head's own time; the machine's is the Working time
    assert (state.tool_runtime_seconds, state.working_seconds) == (15973, 16164)
    assert m2.sent.count(("GET", HEAD_URL)) == 1
    await m2.poll_state(state)
    assert m2.sent.count(("GET", HEAD_URL)) == 1


def test_another_head_is_fitted() -> None:
    m2 = _M2()
    m2._apply_m2_laser_head(HEAD)
    m2._dispatch_push({
        "type": "request", "method": "REPORT",
        "data": {HEAD_URL: {**HEAD, "type": "ANOTHER_HEAD", "workTime": 60}},
    })
    state = XtoolDeviceState()
    m2._apply_latest_to_state(state)
    assert (state.print_tool_type, state.tool_runtime_seconds) == ("ANOTHER_HEAD", 60)


async def test_an_answer_without_a_head_changes_nothing() -> None:
    m2 = _M2()
    m2._apply_m2_laser_head(HEAD)
    m2.replies[HEAD_URL] = {}
    await m2._poll_m2_laser_head()
    assert (m2._latest["print_tool_type"], m2._latest["tool_runtime_seconds"]) == ("LASER_BLUE_20W", 15973)


def test_the_m2_has_both_sensors(hass: HomeAssistant, config_entry) -> None:
    keys = {e.translation_key for e in build_coordinator(hass, M2).build_sensors()}
    assert {"print_tool_type", "tool_runtime"} <= keys
