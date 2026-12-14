"""Another client pairs with the device: nothing is asked until it is done.

While a device waits for its button to pair a client, it reports the mode
SecureConfirm (the P3: P_SECURE_CONFIRM). A request from a connected
client then ends that pairing: an O1 Omni (40.101.015.01.ht9) answered
the pairing client's auth-status poll "503 device is busy" 20 ms after a
poll of Home Assistant, so xTool Studio paired only when the button was
pressed within the first second. With the polls paused, the O1 waited the
full 15 s.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.xtool.const import XtoolStatus
from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.ws_v2 import protocol as ws_v2
from custom_components.xtool.protocols.ws_v2.protocol import WSV2Protocol
from custom_components.xtool.protocols.ws_v2.protocol_dt002 import DT002WSV2Protocol
from custom_components.xtool.protocols.ws_v2.protocol_x1 import X1WSV2Protocol

from .conftest import build_coordinator
from .models.x1_capture import SECURE_CONFIRM_REPORT, STATE_REPORT


def _o1_state(mode: str) -> dict:
    # The O1's state push, as it sent it when a client asked to pair
    return {"type": "request", "method": "REPORT", "data": {"/v1/platform/device/state": {"mode": mode}}}


def test_the_o1_shows_idle_and_holds_back_while_another_client_pairs() -> None:
    protocol = DT002WSV2Protocol("192.0.2.73")
    protocol._dispatch_push(_o1_state("SecureConfirm"))
    assert protocol._latest["status"] is XtoolStatus.IDLE
    assert protocol.other_client_pairing
    protocol._dispatch_push(_o1_state("Idle"))
    assert not protocol.other_client_pairing


def test_the_x1_holds_back_while_another_client_pairs() -> None:
    protocol = X1WSV2Protocol("192.0.2.23")
    protocol._dispatch_push(SECURE_CONFIRM_REPORT)
    assert protocol.other_client_pairing
    # A state push without a mode says nothing about the pairing
    protocol._dispatch_push({**STATE_REPORT, "data": {"/v1/platform/device/state": {"taskId": "T-1"}}})
    assert protocol.other_client_pairing
    protocol._dispatch_push(STATE_REPORT)
    assert not protocol.other_client_pairing


def test_the_p3_holds_back_while_another_client_pairs() -> None:
    protocol = WSV2Protocol("192.0.2.30")
    protocol.set_model(DEVICE_MODELS["P3_V2"])

    def mode(name: str) -> None:
        protocol._dispatch_push({"url": "work/mode_change", "data": {
            "module": "STATUS_CONTROLLER", "type": "MODE_CHANGE", "info": {"mode": name, "subMode": ""},
        }})

    mode("P_SECURE_CONFIRM")
    assert protocol.other_client_pairing
    mode("P_IDLE")
    assert not protocol.other_client_pairing


def test_its_own_pairing_is_not_held_back() -> None:
    """The device also reports SecureConfirm while it pairs this client."""
    protocol = DT002WSV2Protocol("192.0.2.73")
    protocol._pairing_deadline = 1e12
    protocol._dispatch_push(_o1_state("SecureConfirm"))
    assert not protocol.other_client_pairing


def test_holding_back_ends_after_20_seconds(monkeypatch) -> None:
    """In case the device does not report the mode after the pairing."""
    now = [1000.0]
    monkeypatch.setattr(ws_v2.time, "monotonic", lambda: now[0])
    protocol = DT002WSV2Protocol("192.0.2.73")
    protocol._dispatch_push(_o1_state("SecureConfirm"))
    now[0] += 19
    assert protocol.other_client_pairing
    now[0] += 2
    assert not protocol.other_client_pairing


async def test_a_request_waits_until_the_pairing_is_done(v2_protocol, v2_device) -> None:
    await v2_protocol.connect()
    v2_protocol._note_mode("SecureConfirm")
    sent = len(v2_device.outgoing)
    request = asyncio.ensure_future(v2_protocol.request("/v1/device/runningStatus"))
    await asyncio.sleep(0.2)
    assert len(v2_device.outgoing) == sent and not request.done()
    v2_protocol._note_mode("Idle")
    await asyncio.wait_for(request, 2)
    assert v2_device.outgoing[-1]["url"] == "/v1/device/runningStatus"


@pytest.mark.parametrize("model_key", ["DT002_V2", "X1_V2", "P3_V2"])
async def test_the_poll_skips_while_another_client_pairs(hass: HomeAssistant, model_key: str) -> None:
    coordinator = build_coordinator(hass, DEVICE_MODELS[model_key])
    protocol = coordinator.protocol
    protocol.connected = True
    protocol.poll_state = AsyncMock()
    protocol.other_client_pairing = True
    await coordinator._async_poll()
    protocol.poll_state.assert_not_awaited()
    protocol.other_client_pairing = False
    await coordinator._async_poll()
    protocol.poll_state.assert_awaited_once()
