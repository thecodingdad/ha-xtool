"""The M2's temperatures: the fitted head's and the enclosure's.

An idle M2 on firmware 40.141.015 with the 20 W blue laser answers
``/v1/project/laser-head/get-temp`` and ``/v1/project/ntc/temperature``
(Studio's ``getNtcTemperature``) as below; its ``fanTemp`` is -1.0.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant

from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2.protocol_m2 import M2WSV2Protocol

from .conftest import build_coordinator

M2 = DEVICE_MODELS["M2_V2"]
HEAD_URL = "/v1/project/laser-head/get-temp"
NTC_URL = "/v1/project/ntc/temperature"
TEMPERATURES = {"laser_head_temperature", "enclosure_temperature"}


class _M2(M2WSV2Protocol):
    def __init__(self) -> None:
        super().__init__("192.0.2.20")
        self.set_model(M2)
        self._connected = True
        self.replies: dict[str, Any] = {
            HEAD_URL: {"temp": 17.190000534057617},
            NTC_URL: {"fanTemp": -1.0, "topTemp": 22.1234073638916},
        }
        self.sent: list[tuple[str, str]] = []

    async def request(self, url, method="GET", params=None, data=None, timeout=10.0, **_):
        self.sent.append((method, url))
        return self.replies.get(url, {})


async def test_the_temperatures_are_read_with_the_slow_poll() -> None:
    m2 = _M2()
    state = XtoolDeviceState()
    await m2.poll_state(state)
    assert state.laser_head_temperature == pytest.approx(17.19)
    assert state.enclosure_temperature == pytest.approx(22.1234)
    await m2.poll_state(state)
    assert [m2.sent.count(("GET", url)) for url in (HEAD_URL, NTC_URL)] == [1, 1]


async def test_an_empty_answer_keeps_the_last_temperature() -> None:
    m2 = _M2()
    await m2._poll_m2_temperatures()
    m2.replies = {}
    await m2._poll_m2_temperatures()
    state = XtoolDeviceState()
    m2._apply_latest_to_state(state)
    assert state.laser_head_temperature == pytest.approx(17.19)


def test_only_models_that_report_them_have_the_sensors(hass: HomeAssistant, config_entry) -> None:
    for key, model in DEVICE_MODELS.items():
        sensors = [s for s in build_coordinator(hass, model).build_sensors() if s.translation_key in TEMPERATURES]
        assert {s.translation_key for s in sensors} == (TEMPERATURES if model.has_head_temperature else set()), key
        assert all(s.device_class == SensorDeviceClass.TEMPERATURE for s in sensors)
    assert M2.has_head_temperature
