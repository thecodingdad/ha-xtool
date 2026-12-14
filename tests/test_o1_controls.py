"""O1 Omni controls send what xTool Studio's DT002 extension sends.

The replies have the shapes in docs/PROTOCOL.md (O1 Omni protocol) and
the requests are the ones Studio's DT002 extension v0.7.5 sends; they
are not yet confirmed on a printer.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN
from custom_components.xtool.protocols.ws_v2 import XTOOL_O1_OMNI_WSV2
from custom_components.xtool.protocols.ws_v2.protocol_dt002 import (
    DT002WSV2Protocol,
)

SERIAL = "MDTKTEST0001"
HOST = "192.0.2.33"
TASK_ID = "task-1"

REPLIES: dict[tuple[str, str], Any] = {
    ("GET", "/v1/platform/device/machine-info"): {
        "deviceCode": "DT002", "deviceName": "xTool Omni Printer O1", "sn": SERIAL,
        "firmware": {"version": "40.101.015.01.ht9", "modules": []},
    },
    ("GET", "/v1/platform/wifi/connected-info"): {"mac_addr": "02:00:00:00:00:01"},
    ("GET", "/v1/project/device/peripheral-status"): {
        "doors": [{"type": 1, "status": False}, {"type": 2, "status": False}],
        "lid": False, "filter": True, "pallet": 0,
    },
    ("GET", "/v1/project/device/fill-light"): {
        "on": True, "brightness": 1000, "autoOffSec": 600, "remainSec": 412, "suppressed": False,
    },
    ("GET", "/v1/project/task/list"): {
        "print_tasks": [{
            "id": TASK_ID, "name": "Mug", "status": "PRINTING",
            "currentPrintPass": 1, "totalPrintPass": 4,
            "processingTime": 10, "estimateTime": 100,
        }],
        "history_tasks": [],
    },
    # The reply's data is a JSON string
    ("GET", "/v1/project/device/config/all"): json.dumps({
        "beepEnable": True, "airPurifierSpeed": 0, "fillLightAutoOffTime": 600,
    }),
}


class FakeO1(DT002WSV2Protocol):
    """An O1 that answers from ``REPLIES`` and records what it was sent."""

    def __init__(self, host: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(host, *args, **kwargs)
        self.replies = dict(REPLIES)
        self.sent: list[tuple[str, str, dict | None, dict | None]] = []

    @property
    def connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def request(
        self,
        url: str,
        method: str = "GET",
        params: dict | None = None,
        data: dict | None = None,
        timeout: float = 10.0,
        _skip_connect: bool = False,
    ) -> Any:
        self.sent.append((method.upper(), url, params, data))
        return self.replies.get((method.upper(), url), {})


@pytest.fixture
async def o1(hass: HomeAssistant) -> AsyncIterator[FakeO1]:
    """The integration set up against the fake O1."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="xTool Omni Printer O1",
        data={
            "host": HOST, "serial_number": SERIAL, "device_name": "xTool Omni Printer O1",
            "firmware_version": "40.101.015.01.ht9", "laser_power_watts": 0,
            "model_key": "DT002_V2", "pairing_token": "test-token",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(XTOOL_O1_OMNI_WSV2, "protocol_class", FakeO1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry.runtime_data.protocol
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
    assert found is not None, f"{platform}.{key}"
    return found


async def set_mode(hass: HomeAssistant, protocol: FakeO1, mode: str) -> None:
    """The O1 pushes its state-machine mode."""
    protocol._dispatch_event({
        "type": "request", "method": "REPORT", "params": {},
        "data": {"/v1/platform/device/state": {"mode": mode}},
    })
    await hass.async_block_till_done()


async def test_the_o1_creates_its_controls(hass: HomeAssistant, o1) -> None:
    for platform, key in (
        ("light", "fill_light"),
        ("switch", "beep_enable"),
        ("switch", "air_purifier"),
        ("number", "fill_light_auto_off"),
        ("button", "pause_print"),
        ("button", "resume_print"),
        ("button", "start_print"),
        ("button", "cancel_print"),
        ("button", "wake_up"),
    ):
        entity_id(hass, platform, key)
    registry = er.async_get(hass)
    # Not the laser controls, whose routes the O1 does not have
    for platform, key in (
        ("button", "pause_job"), ("button", "resume_job"), ("button", "cancel_job"),
        ("number", "smoking_fan_duration"), ("switch", "gap_check"),
    ):
        assert registry.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}") is None, key


async def test_the_controls_show_what_the_o1_reports(hass: HomeAssistant, o1) -> None:
    assert hass.states.get(entity_id(hass, "light", "fill_light")).state == "on"
    assert hass.states.get(entity_id(hass, "switch", "beep_enable")).state == "on"
    assert hass.states.get(entity_id(hass, "switch", "air_purifier")).state == "off"
    assert hass.states.get(entity_id(hass, "number", "fill_light_auto_off")).state == "10"


@pytest.mark.parametrize(("domain", "service", "platform", "key", "data", "sent"), [
    ("light", "turn_off", "light", "fill_light", {},
     ("POST", "/v1/project/device/fill-light", None, {"action": "off"})),
    ("light", "turn_on", "light", "fill_light", {},
     ("POST", "/v1/project/device/fill-light", None, {"action": "on"})),
    ("switch", "turn_off", "switch", "beep_enable", {},
     ("PUT", "/v1/platform/device/config", None, {"beepEnable": False})),
    ("switch", "turn_on", "switch", "air_purifier", {},
     ("PUT", "/v1/platform/device/config", None, {"airPurifierSpeed": 500})),
    ("switch", "turn_off", "switch", "air_purifier", {},
     ("PUT", "/v1/platform/device/config", None, {"airPurifierSpeed": 0})),
    ("number", "set_value", "number", "fill_light_auto_off", {"value": 15},
     ("PUT", "/v1/platform/device/config", None, {"fillLightAutoOffTime": 900})),
    ("number", "set_value", "number", "fill_light_auto_off", {"value": 0},
     ("PUT", "/v1/platform/device/config", None, {"fillLightAutoOffTime": 0})),
])
async def test_settings_send_what_studio_sends(
    hass: HomeAssistant, o1, domain, service, platform, key, data, sent,
) -> None:
    o1.sent.clear()
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity_id(hass, platform, key), **data}, blocking=True,
    )
    assert sent in o1.sent


async def test_a_setting_shows_its_new_value(hass: HomeAssistant, o1) -> None:
    purifier = entity_id(hass, "switch", "air_purifier")
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: purifier}, blocking=True)
    assert hass.states.get(purifier).state == "on"


@pytest.mark.parametrize(("mode", "key", "sent"), [
    ("WorkPlay", "pause_print",
     ("POST", "/v1/project/device/control", {"action": "PAUSE"}, None)),
    ("WorkPause", "resume_print",
     ("POST", "/v1/project/device/control", {"action": "RESUME"}, None)),
    ("WorkReady", "start_print",
     ("POST", "/v1/project/device/control", {"action": "START"}, None)),
    ("WorkPlay", "cancel_print",
     ("POST", "/v1/project/task/cancel", None, {"id": TASK_ID})),
    ("WorkPause", "cancel_print",
     ("POST", "/v1/project/task/cancel", None, {"id": TASK_ID})),
    ("Sleep", "wake_up",
     ("GET", "/v1/project/sleep-wakeup", None, None)),
])
async def test_job_buttons_send_what_studio_sends(hass: HomeAssistant, o1, mode, key, sent) -> None:
    await set_mode(hass, o1, mode)
    o1.sent.clear()
    await hass.services.async_call(
        "button", "press", {ATTR_ENTITY_ID: entity_id(hass, "button", key)}, blocking=True,
    )
    assert sent in o1.sent


@pytest.mark.parametrize(("mode", "available"), [
    ("Idle", set()),
    ("Sleep", {"wake_up"}),
    ("WorkPlay", {"pause_print", "cancel_print"}),
    ("WorkPause", {"resume_print", "cancel_print"}),
    ("WorkReady", {"start_print", "cancel_print"}),
])
async def test_job_buttons_only_when_studio_offers_them(hass: HomeAssistant, o1, mode, available) -> None:
    await set_mode(hass, o1, mode)
    shown = {
        key
        for key in ("pause_print", "resume_print", "start_print", "cancel_print", "wake_up")
        if hass.states.get(entity_id(hass, "button", key)).state != STATE_UNAVAILABLE
    }
    assert shown == available


async def test_no_cancel_without_a_task(hass: HomeAssistant, o1) -> None:
    o1._clear_task()
    await set_mode(hass, o1, "WorkPlay")
    o1.sent.clear()
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {ATTR_ENTITY_ID: entity_id(hass, "button", "cancel_print")}, blocking=True,
        )
    assert err.value.translation_key == "no_print_job"
    assert not [s for s in o1.sent if s[1] == "/v1/project/task/cancel"]


async def test_the_fill_light_follows_the_poll(hass: HomeAssistant, o1) -> None:
    """The O1 pushes no fill-light change: its auto-off shows on the next poll."""
    o1.replies[("GET", "/v1/project/device/fill-light")] = {"on": False}
    await hass.config_entries.async_entries(DOMAIN)[0].runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id(hass, "light", "fill_light")).state == "off"
