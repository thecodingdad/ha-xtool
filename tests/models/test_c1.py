"""xTool C1 (DQ003): checked against what a real C1 answered (``c1_capture``).

The C1 speaks UCP, Studio's Connect-RPC protocol: identity without a
token, pairing with its button, readings through capabilities, an event
stream, its job list and its settings.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN, XtoolStatus
from custom_components.xtool.discovery import DiscoveredDevice, identify_host
from custom_components.xtool.protocols import DEVICE_MODELS, detect_models, validate_connection
from custom_components.xtool.protocols.base import ConnectionInfo, PairingRequired, XtoolDeviceState
from custom_components.xtool.protocols.ucp.protocol import (
    UCP_INVOKE,
    UCP_JOB_CONTROL,
    UCP_LIST_JOBS,
    UCP_PAIR,
    UCP_SUBSCRIBE,
    UCP_WATCH_PAIRING,
    UcpProtocol,
    ucp_status,
)

from .c1_capture import (
    BUTTON_EVENT,
    DOUBLE_CLICK_EVENT,
    FEED_STARTED_EVENT,
    FIRMWARE,
    HOST,
    LID_CLOSED_EVENT,
    LID_OPENED_EVENT,
    LIST_DEVICES,
    LONG_PRESS_EVENT,
    MODE_CHANGED_EVENT,
    PAIR_AUTHORIZED,
    PAIR_WAITING,
    PREFERENCE_CHANGED_EVENT,
    SERIAL,
    STATUS,
    STATUS_SNAPSHOT_EVENT,
    TOKEN,
    WATCH_TIMEOUT,
    WATCH_WAITING,
    WLAN,
    FakeC1,
)

C1 = DEVICE_MODELS["C1_UCP"]

EXPECTED_ENTITIES = {
    ("binary_sensor", "alarm"),
    ("binary_sensor", "cover_open"),
    ("binary_sensor", "material_loaded"),
    ("binary_sensor", "mat_present"),
    ("binary_sensor", "material_on_mat"),
    ("button", "cancel_job"),
    ("button", "pause_job"),
    ("button", "resume_job"),
    ("event", "button"),
    ("event", "job"),
    ("select", "scan_precision"),
    ("sensor", "error_code"),
    ("sensor", "inkjet_type"),
    ("sensor", "ip_address"),
    ("sensor", "inkjet_ink_c"),
    ("sensor", "inkjet_ink_k"),
    ("sensor", "inkjet_ink_m"),
    ("sensor", "inkjet_ink_y"),
    ("sensor", "last_job_time"),
    ("sensor", "session_count"),
    ("sensor", "standby_seconds"),
    ("sensor", "status"),
    ("sensor", "task_progress"),
    ("sensor", "tool_slot_a"),
    ("sensor", "tool_slot_b"),
    ("sensor", "wifi_signal"),
    ("sensor", "working_seconds"),
    ("switch", "auto_feed"),
    ("switch", "ink_post_print_maintenance"),
    ("switch", "ink_pre_print_maintenance"),
    ("switch", "ink_scheduled_maintenance"),
    ("update", "firmware_update"),
}

EXPECTED_STATES = {
    "sensor.status": "sleeping",
    "sensor.task_progress": "100.0",
    "sensor.inkjet_ink_c": "100",
    "sensor.inkjet_ink_m": "100",
    "sensor.inkjet_ink_y": "100",
    "sensor.inkjet_ink_k": "99",
    "sensor.inkjet_type": "pigment",
    "sensor.ip_address": WLAN["ip_address"],
    "sensor.tool_slot_a": "inkjet",
    "sensor.tool_slot_b": "fine_cut_knife",
    "sensor.session_count": "5",
    "sensor.last_job_time": "34",
    "sensor.wifi_signal": "-61",
    "binary_sensor.cover_open": "off",
    "binary_sensor.material_loaded": "off",
    "binary_sensor.mat_present": "on",
    "binary_sensor.material_on_mat": "off",
    "binary_sensor.alarm": "off",
    "sensor.error_code": "none",
    "select.scan_precision": "300",
    "switch.auto_feed": "on",
    "switch.ink_pre_print_maintenance": "on",
    "switch.ink_post_print_maintenance": "off",
    "switch.ink_scheduled_maintenance": "on",
}


def entity_id(short: str) -> str:
    domain, key = short.split(".", 1)
    return f"{domain}.xtool_c1_{SERIAL.lower()}_{key}"


def _c1(pair_replies: list[dict[str, Any]], watch_events: list[dict[str, Any]] = ()) -> type[FakeC1]:
    """A FakeC1 class whose Pair and WatchPairing answer as given."""

    class _C1(FakeC1):
        def __init__(self, host: str, *args: Any, **kwargs: Any) -> None:
            super().__init__(host, *args, **kwargs)
            self.pair_replies = list(pair_replies)
            self.watch_events = list(watch_events)

    return _C1


async def _connected() -> FakeC1:
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    await protocol.connect()
    return protocol


@pytest.fixture
async def c1(hass: HomeAssistant) -> AsyncIterator[tuple[MockConfigEntry, FakeC1]]:
    """The integration set up against the captured C1."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="xTool C1",
        data={
            "host": HOST, "serial_number": SERIAL, "device_name": "xTool C1",
            "firmware_version": FIRMWARE, "laser_power_watts": 0,
            "model_key": "C1_UCP", "pairing_token": TOKEN,
        },
    )
    entry.add_to_hass(hass)
    with patch.object(C1, "protocol_class", FakeC1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, entry.runtime_data.protocol
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


# --- Identity and setup ---------------------------------------------------


def test_found_by_its_device_code() -> None:
    assert detect_models("DQ003") == [C1]


async def test_the_ucp_port_identifies_it() -> None:
    """No UDP reply: ListDevices on port 23333 names it, as Studio's probe does."""
    with (
        patch("custom_components.xtool.discovery._probe_v1", AsyncMock(return_value=[])),
        patch("custom_components.xtool.discovery._probe_v2", AsyncMock(return_value=[])),
        patch.object(UcpProtocol, "_post", AsyncMock(return_value=(200, LIST_DEVICES))),
    ):
        found = await identify_host(HOST)
    assert (found.name, found.device_code, found.protocol_version, found.serial_number) == (
        "xTool C1", "DQ003", "UCP", SERIAL,
    )


def _found_c1(name: str = "Plotter") -> DiscoveredDevice:
    # Renamed on the device: the device code still names the model
    return DiscoveredDevice(ip=HOST, name=name, version="", protocol_version="UCP",
                            serial_number=SERIAL, device_code="DQ003")


async def test_setup_asks_for_the_button() -> None:
    with (
        patch("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=_found_c1())),
        patch.object(C1, "protocol_class", _c1([PAIR_WAITING])),
    ):
        assert await validate_connection(HOST) == "pairing_required"


async def test_pairing_with_the_button() -> None:
    """Pair waits for the button; WatchPairing brings the tokens."""
    with (
        patch("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=_found_c1())),
        patch.object(C1, "protocol_class", _c1([PAIR_WAITING], [WATCH_WAITING, PAIR_AUTHORIZED])),
    ):
        info = await validate_connection(HOST, pairing_timeout=5)
    assert isinstance(info, ConnectionInfo)
    assert (info.model_id, info.protocol_version, info.serial_number, info.firmware_version, info.pairing_token) == (
        "C1", "UCP", SERIAL, FIRMWARE, TOKEN,
    )


async def test_no_button_press_in_time() -> None:
    with (
        patch("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=_found_c1())),
        patch.object(C1, "protocol_class", _c1([PAIR_WAITING], [WATCH_WAITING, WATCH_TIMEOUT])),
    ):
        assert await validate_connection(HOST, pairing_timeout=5) == "pairing_timeout"


async def test_a_stored_token_pairs_without_the_button() -> None:
    protocol = await _connected()
    pair = next(body for path, body in protocol.sent if path == UCP_PAIR)
    assert pair == {"client_info": "HomeAssistant", "token": TOKEN}
    assert not any(path == UCP_WATCH_PAIRING for path, _ in protocol.sent)
    await protocol.disconnect()


async def test_a_new_permanent_token_is_stored() -> None:
    stored: list[str] = []
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.on_pairing_token = stored.append
    protocol.pair_replies = [PAIR_WAITING]
    protocol.watch_events = [PAIR_AUTHORIZED]
    await protocol.pair(5)
    assert stored == [TOKEN]
    await protocol.disconnect()


async def test_an_expired_session_pairs_again_silently() -> None:
    """401 on a call: Pair with the stored token, then the call again."""
    protocol = await _connected()
    protocol.sent.clear()
    protocol.refuse_session = 1
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert [path for path, _ in protocol.sent[:3]] == [UCP_INVOKE, UCP_PAIR, UCP_INVOKE]
    assert state.status == XtoolStatus.SLEEPING
    await protocol.disconnect()


async def test_a_forgotten_client_needs_the_button_again() -> None:
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    protocol.pair_replies = [PAIR_WAITING]
    with pytest.raises(PairingRequired):
        await protocol.connect()
    await protocol.disconnect()


# --- Readings ---------------------------------------------------------------


async def test_the_poll_reads_every_value() -> None:
    protocol = await _connected()
    try:
        state = XtoolDeviceState()
        await protocol.poll_state(state)
        assert (state.status, state.task_progress) == (XtoolStatus.SLEEPING, 100.0)
        assert (state.cover_open, state.material_loaded) == (False, False)
        assert (state.inkjet_ink_c, state.inkjet_ink_m, state.inkjet_ink_y, state.inkjet_ink_k) == (100, 100, 100, 99)
        assert (state.tool_slot_a, state.tool_slot_b) == ("inkjet", "fine_cut_knife")
        assert (state.session_count, state.working_seconds, state.standby_seconds, state.last_job_time_seconds) == (
            5, 279, 192405, 34,
        )
        assert state.wifi_signal == -61
    finally:
        await protocol.disconnect()


async def test_the_slow_reads_run_every_sixth_poll() -> None:
    protocol = await _connected()
    protocol.sent.clear()
    for _ in range(6):
        await protocol.poll_state(XtoolDeviceState())
    read = [body["capabilityId"] for path, body in protocol.sent if path == UCP_INVOKE]
    assert read.count("/sys/device/status/main@1") == 6
    assert read.count("/sys/device/summary/main@1") == 1
    await protocol.disconnect()


@pytest.mark.parametrize(("mode", "sub_mode", "status"), [
    ("idle", "unloaded", XtoolStatus.IDLE),
    ("sleep", "", XtoolStatus.SLEEPING),
    ("job_ready", "loaded", XtoolStatus.PROCESSING_READY),
    ("working", "", XtoolStatus.PROCESSING),
    ("running", "processing", XtoolStatus.PROCESSING),
    ("running", "scanning", XtoolStatus.MEASURING),
    ("paused", "", XtoolStatus.PAUSED),
    ("something_new", "", XtoolStatus.UNKNOWN),
])
def test_statuses_as_studio_shows_them(mode: str, sub_mode: str, status: XtoolStatus) -> None:
    assert ucp_status(mode, sub_mode) == status


async def test_events_show_at_once() -> None:
    protocol = await _connected()
    for event in (
        STATUS_SNAPSHOT_EVENT, MODE_CHANGED_EVENT, LID_CLOSED_EVENT, BUTTON_EVENT, DOUBLE_CLICK_EVENT, LONG_PRESS_EVENT,
    ):
        assert protocol.dispatch_event(event)
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert (state.status, state.material_loaded, state.cover_open) == (XtoolStatus.IDLE, False, False)
    assert protocol.pending_button_events == ["short_press", "double_press", "long_press"]
    assert protocol.dispatch_event(LID_OPENED_EVENT)
    protocol.apply_latest_to_state(state)
    assert state.cover_open is True
    await protocol.disconnect()


async def test_a_silent_event_stream_is_opened_again() -> None:
    """A heartbeat comes every 4 s; a stream that falls silent without closing is opened again."""
    with (
        patch("custom_components.xtool.protocols.ucp.protocol.UCP_EVENT_SILENCE", 0.05),
        patch("custom_components.xtool.protocols.ucp.protocol.UCP_EVENT_RETRY", 0),
    ):
        protocol = await _connected()
        await asyncio.sleep(0.3)
        assert sum(path == UCP_SUBSCRIBE for path, _ in protocol.sent) >= 2
        await protocol.disconnect()


async def test_a_changed_setting_shows_at_once() -> None:
    protocol = await _connected()
    await protocol.poll_state(XtoolDeviceState())
    assert protocol.dispatch_event(PREFERENCE_CHANGED_EVENT)
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert state.device_config["cis_dpi"] == 600
    await protocol.disconnect()


# --- Jobs -------------------------------------------------------------------


async def _polled() -> FakeC1:
    protocol = await _connected()
    await protocol.poll_state(XtoolDeviceState())
    return protocol


async def test_jobs_before_home_assistant_are_no_events() -> None:
    """The first look at the job list only learns the newest job."""
    protocol = await _polled()
    assert protocol.pending_job_events == []
    await protocol.disconnect()


@pytest.mark.parametrize(("states", "events"), [
    # A new job runs, is paused, resumed and finishes
    (["JOB_RUNNING", "JOB_PAUSED", "JOB_RUNNING", "JOB_SUCCEEDED"], ["started", "paused", "resumed", "finished"]),
    # It waits for the C1's button, then runs and is cancelled
    (["JOB_QUEUED", "JOB_RUNNING", "JOB_CANCELED"], ["started", "cancelled"]),
    (["JOB_RUNNING", "JOB_FAILED"], ["started", "failed"]),
    # Cancelled while it waited
    (["JOB_QUEUED", "JOB_CANCELED"], ["cancelled"]),
])
async def test_job_changes_become_job_events(states: list[str], events: list[str]) -> None:
    protocol = await _polled()
    for state in states:
        protocol.set_job(state, job_id="new-job")
        await protocol.poll_state(XtoolDeviceState())
    assert protocol.pending_job_events == events
    await protocol.disconnect()


async def test_feeding_material_is_no_job() -> None:
    """Placed material: the C1 feeds and scans it; the job list stays the same."""
    protocol = await _polled()
    assert protocol.dispatch_event(FEED_STARTED_EVENT)
    await protocol._job_task
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert state.status == XtoolStatus.MEASURING
    assert protocol.pending_job_events == []
    await protocol.disconnect()


async def test_a_mode_change_looks_at_the_job_at_once() -> None:
    protocol = await _polled()
    pushed: list[bool] = []
    protocol.on_push = lambda: pushed.append(True)
    protocol.set_job("JOB_RUNNING", job_id="new-job")
    protocol.dispatch_event(MODE_CHANGED_EVENT)
    await protocol._job_task
    assert (protocol.pending_job_events, pushed) == (["started"], [True])
    await protocol.disconnect()


async def test_a_job_over_before_the_look_still_shows_how_it_ended() -> None:
    protocol = await _polled()
    protocol.set_job("JOB_SUCCEEDED", job_id="new-job")
    protocol.dispatch_event(MODE_CHANGED_EVENT)
    await protocol._job_task
    assert protocol.pending_job_events == ["finished"]
    await protocol.disconnect()


@pytest.mark.parametrize(("action", "state"), [
    ("pause", "JOB_RUNNING"), ("resume", "JOB_PAUSED"), ("cancel", "JOB_QUEUED"), ("cancel", "JOB_PAUSED"),
])
async def test_the_job_is_controlled_by_its_id(action: str, state: str) -> None:
    protocol = await _polled()
    protocol.set_job(state, job_id="new-job")
    assert await protocol.control_job(action)
    assert protocol.sent[-1] == (UCP_JOB_CONTROL[action], {"jobId": "new-job"})
    await protocol.disconnect()


@pytest.mark.parametrize(("action", "state"), [
    ("pause", "JOB_SUCCEEDED"), ("pause", "JOB_PAUSED"), ("resume", "JOB_RUNNING"), ("cancel", "JOB_CANCELED"),
])
async def test_a_job_that_cannot_change_is_left_alone(action: str, state: str) -> None:
    """The C1 would refuse it (failed_precondition): nothing is sent."""
    protocol = await _polled()
    protocol.set_job(state)
    protocol.sent.clear()
    assert not await protocol.control_job(action)
    assert protocol.sent and all(path == UCP_LIST_JOBS for path, _ in protocol.sent)
    await protocol.disconnect()


# --- Errors -----------------------------------------------------------------


async def test_the_error_mode_shows_its_code() -> None:
    """A code from the C1's own error history, as its error mode carries it."""
    protocol = await _connected()
    protocol.capabilities[("/sys/device/status/main@1", "Get")] = {
        **STATUS, "mode": "error", "error_code": "ERROR_CODE_DEVICE_HOME_FAULT", "error_type": "limit",
    }
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert (state.alarm_present, state.error_code) == (True, "ERROR_CODE_DEVICE_HOME_FAULT")
    protocol.dispatch_event(MODE_CHANGED_EVENT)
    protocol.apply_latest_to_state(state)
    assert (state.alarm_present, state.error_code) == (False, "none")
    await protocol.disconnect()


# --- Home Assistant ---------------------------------------------------------


async def test_the_c1_creates_its_entities(hass: HomeAssistant, c1) -> None:
    entry, _ = c1
    created = {
        (e.domain, e.unique_id.removeprefix(f"{SERIAL}_"))
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert created == EXPECTED_ENTITIES


async def test_the_entities_show_what_the_c1_reports(hass: HomeAssistant, c1) -> None:
    shown = {short: hass.states.get(entity_id(short)) for short in EXPECTED_STATES}
    assert {short: s.state if s else None for short, s in shown.items()} == EXPECTED_STATES


async def test_a_button_press_fires_the_button_event(hass: HomeAssistant, c1) -> None:
    _, protocol = c1
    protocol.dispatch_event(BUTTON_EVENT)
    protocol.on_push()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("event.button")).attributes["event_type"] == "short_press"


@pytest.mark.parametrize(("event", "event_type"), [
    (DOUBLE_CLICK_EVENT, "double_press"), (LONG_PRESS_EVENT, "long_press"),
])
async def test_a_double_click_or_long_press_fires_the_button_event(
    hass: HomeAssistant, c1, event: dict[str, Any], event_type: str,
) -> None:
    _, protocol = c1
    protocol.dispatch_event(event)
    protocol.on_push()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("event.button")).attributes["event_type"] == event_type


async def _press(hass: HomeAssistant, button: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id(button)}, blocking=True)


async def test_the_job_buttons_pause_resume_and_cancel(hass: HomeAssistant, c1) -> None:
    entry, protocol = c1
    protocol.set_job("JOB_RUNNING", job_id="new-job")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("event.job")).attributes["event_type"] == "started"
    for button, action, event in (
        ("button.pause_job", "pause", "paused"),
        ("button.resume_job", "resume", "resumed"),
        ("button.cancel_job", "cancel", "cancelled"),
    ):
        await _press(hass, button)
        # The press asks for a poll; the debouncer may hold the next one back
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert (UCP_JOB_CONTROL[action], {"jobId": "new-job"}) in protocol.sent
        assert hass.states.get(entity_id("event.job")).attributes["event_type"] == event


async def test_a_job_button_without_a_job_says_so(hass: HomeAssistant, c1) -> None:
    _, protocol = c1
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, "button.pause_job")
    assert raised.value.translation_key == "no_job_to_pause"
    assert not any(path in UCP_JOB_CONTROL.values() for path, _ in protocol.sent)


@pytest.mark.parametrize(("domain", "service", "data", "entity", "preference", "value", "shown"), [
    ("switch", "turn_off", {}, "switch.auto_feed", "auto_feed", False, "off"),
    ("switch", "turn_on", {}, "switch.ink_post_print_maintenance", "ink_post_print_enabled", True, "on"),
    ("switch", "turn_off", {}, "switch.ink_pre_print_maintenance", "ink_pre_print_enabled", False, "off"),
    ("switch", "turn_off", {}, "switch.ink_scheduled_maintenance", "ink_scheduled_enabled", False, "off"),
    ("select", "select_option", {"option": "600"}, "select.scan_precision", "cis_dpi", 600, "600"),
])
async def test_the_settings_write_as_studio_does(
    hass: HomeAssistant, c1, domain: str, service: str, data: dict[str, Any],
    entity: str, preference: str, value: Any, shown: str,
) -> None:
    _, protocol = c1
    await hass.services.async_call(domain, service, {"entity_id": entity_id(entity), **data}, blocking=True)
    await hass.async_block_till_done()
    assert (UCP_INVOKE, {
        "deviceId": "10000000000000001", "capabilityId": "/sys/preferences/main@1",
        "operation": "Set", "params": {preference: value}, "sync": True,
    }) in protocol.sent
    assert hass.states.get(entity_id(entity)).state == shown


async def test_a_setting_changed_in_studio_shows(hass: HomeAssistant, c1) -> None:
    _, protocol = c1
    protocol.dispatch_event(PREFERENCE_CHANGED_EVENT)
    protocol.on_push()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("select.scan_precision")).state == "600"


async def test_a_forgotten_client_starts_reauth(hass: HomeAssistant, c1) -> None:
    entry, protocol = c1
    await protocol.disconnect()
    protocol.pair_replies = [PAIR_WAITING]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert any(flow["context"]["source"] == "reauth" for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN))
