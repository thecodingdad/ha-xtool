"""The xTool X1 (JS001), as a real X1 behaves.

Built from what an X1 on firmware 40.140.003.01.ht18 answered (see
x1_capture.py) and, for the pushes it did not send while captured
(feeder sensors, job notices), from the shapes Studio's X1 extension
(``xcs-ext-js001``) reads. The X1 shares the M2's platform 2.0 code:
when one of these tests fails after a change made for the M2, that
change reached the X1.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN, XtoolStatus
from custom_components.xtool.protocols import DEVICE_MODELS, detect_models
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2.live_video import LiveStreamSource, LiveVideoTakenOver
from custom_components.xtool.protocols.ws_v2.protocol import LiveVideoBusy

from custom_components.xtool.protocols.accessories.fire_extinguisher import parse_fire_box_info

from custom_components.xtool.protocols.accessories.purifier import parse_purifier_info

from .x1_capture import (
    AP2_REPORTS,
    AP2_SERIAL,
    FIRE_BOX_REPORT,
    FIRE_BOX_SERIAL,
    FILL_LIGHT_REPORT,
    FIRMWARE,
    HOST,
    KEY_NOTICE,
    LID_CLOSED_REPORT,
    LID_OPENED_REPORT,
    SECURE_CONFIRM_REPORT,
    SERIAL,
    STATE_REPORT,
    TASK_ID,
    FakeX1,
)

X1 = DEVICE_MODELS["X1_V2"]

# What the X1 creates, as (platform, key).
EXPECTED_ENTITIES = {
    ("binary_sensor", "alarm"),
    ("binary_sensor", "cover_open"),
    ("binary_sensor", "diode_laser_installed"),
    ("binary_sensor", "feeder_front_sensor"),
    ("binary_sensor", "feeder_installed"),
    ("binary_sensor", "feeder_rear_sensor"),
    ("binary_sensor", "inkjet_module_installed"),
    ("binary_sensor", "machine_lock"),
    ("button", "cancel_job"),
    ("button", "feeder_release"),
    ("button", "reconnect_bluetooth_accessories"),
    ("button", "pause_job"),
    ("button", "resume_job"),
    ("camera", "camera_far"),
    ("camera", "camera_near"),
    ("event", "error"),
    ("event", "fire_warning"),
    ("event", "job"),
    ("light", "fill_light_left"),
    ("light", "fill_light_near"),
    ("light", "fill_light_right"),
    ("number", "camera_far_thumbnail_refresh"),
    ("number", "camera_near_thumbnail_refresh"),
    ("number", "smoking_fan_duration"),
    ("select", "exhaust_fan_speed"),
    ("select", "flame_alarm_sensitivity"),
    ("sensor", "cpu_temp"),
    ("sensor", "last_job_time"),
    ("sensor", "laser_backpack"),
    ("sensor", "position_x"),
    ("sensor", "position_y"),
    ("sensor", "session_count"),
    ("sensor", "standby_seconds"),
    ("sensor", "status"),
    ("sensor", "task_id"),
    ("sensor", "task_time"),
    ("sensor", "wifi_signal"),
    ("sensor", "working_seconds"),
    ("switch", "beep_enable"),
    ("switch", "trial_run_check"),
    ("update", "firmware_update"),
    # The SafetyPro AP2 and the Fire Safety Set 2, read only
    *(("sensor", f"accessory_purifier_{AP2_SERIAL}_{key}") for key in (
        "sn", "gear", "filter_pre", "filter_medium", "filter_carbon",
        "filter_dense_carbon", "filter_hepa",
    )),
    ("update", f"accessory_purifier_{AP2_SERIAL}_firmware"),
    ("update", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_firmware"),
    ("binary_sensor", f"accessory_purifier_{AP2_SERIAL}_running"),
    ("select", f"accessory_purifier_{AP2_SERIAL}_level_select"),
    *(("sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_{key}") for key in (
        "sn", "gas_level", "gas_remaining",
    )),
    *(("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_{key}") for key in (
        "spraying", "cylinder_installed", "gas_low", "drive_fault", "calibration_needed",
    )),
}

# The accessories' states: (platform, key) → state.
EXPECTED_ACCESSORY_STATES = {
    ("sensor", f"accessory_purifier_{AP2_SERIAL}_gear"): "auto",
    ("binary_sensor", f"accessory_purifier_{AP2_SERIAL}_running"): "off",
    ("select", f"accessory_purifier_{AP2_SERIAL}_level_select"): "auto",
    ("sensor", f"accessory_purifier_{AP2_SERIAL}_filter_pre"): "98.0",
    ("sensor", f"accessory_purifier_{AP2_SERIAL}_filter_medium"): "99.0",
    ("sensor", f"accessory_purifier_{AP2_SERIAL}_filter_hepa"): "100.0",
    ("sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_gas_level"): "3",
    ("sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_gas_remaining"): "410",
    ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_spraying"): "off",
    ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_cylinder_installed"): "on",
    ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_gas_low"): "off",
    ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_drive_fault"): "off",
    ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_calibration_needed"): "off",
}

# The states the captured replies show.
EXPECTED_STATES = {
    "binary_sensor.alarm": "off",
    "binary_sensor.cover_open": "off",
    "binary_sensor.diode_laser_installed": "on",
    "binary_sensor.feeder_front_sensor": "off",
    "binary_sensor.feeder_installed": "on",
    "binary_sensor.feeder_rear_sensor": "off",
    "binary_sensor.inkjet_module_installed": "off",
    "binary_sensor.machine_lock": "on",
    "light.fill_light_left": "on",
    "light.fill_light_near": "off",
    "light.fill_light_right": "on",
    "number.smoking_fan_duration": "20.0",
    "select.exhaust_fan_speed": "75",
    "select.flame_alarm_sensitivity": "high",
    "sensor.laser_backpack": "none",
    "sensor.position_x": "0.0",
    "sensor.position_y": "0.0",
    "sensor.session_count": "13",
    "sensor.standby_seconds": "5.00611111111111",  # 18022 s, shown in hours
    "sensor.status": "idle",
    "sensor.wifi_signal": "-55",
    "sensor.working_seconds": "1.315",
    "switch.beep_enable": "on",
    "switch.trial_run_check": "on",
}


def entity_id(short: str) -> str:
    """``switch.beep_enable`` → ``switch.xtool_x1_<serial>_beep_enable``."""
    domain, key = short.split(".", 1)
    return f"{domain}.xtool_x1_{SERIAL.lower()}_{key}"


@pytest.fixture
async def x1(hass: HomeAssistant) -> AsyncIterator[tuple[MockConfigEntry, FakeX1]]:
    """The integration set up against the captured X1."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="xTool X1",
        data={
            "host": HOST, "serial_number": SERIAL, "device_name": "xTool_X1_000000",
            "firmware_version": FIRMWARE, "laser_power_watts": 0,
            "model_key": "X1_V2", "pairing_token": "test-token",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(X1, "protocol_class", FakeX1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, entry.runtime_data.protocol
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _protocol() -> FakeX1:
    protocol = FakeX1(HOST)
    protocol.set_model(X1)
    protocol._connected = True
    return protocol


def _report(url: str, payload: dict) -> dict:
    return {"type": "request", "method": "REPORT", "params": {}, "data": {url: payload}}


def _notice(name: str, **entry) -> dict:
    return {"type": "request", "method": "NOTIFY", "params": {}, "data": [{"name": name, "level": "NOTICE", **entry}]}


# --- Identity -----------------------------------------------------------


def test_found_by_its_discovery_name() -> None:
    for name in ("xTool_X1_000000", "JS001"):
        assert [m for m in detect_models(name) if m.protocol_version == "V2"] == [X1]


async def test_device_info() -> None:
    info = await _protocol().get_device_info()
    assert (info.serial_number, info.device_name, info.main_firmware) == (SERIAL, "xTool_X1_000000", FIRMWARE)


# --- Entities and their states -----------------------------------------


async def test_the_x1_creates_its_entities(hass: HomeAssistant, x1) -> None:
    entry, _ = x1
    registry = er.async_get(hass)
    created = {
        (e.domain, e.unique_id.removeprefix(f"{SERIAL}_"))
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert created == EXPECTED_ENTITIES


async def test_the_entities_show_what_the_x1_reports(hass: HomeAssistant, x1) -> None:
    shown = {short: hass.states.get(entity_id(short)) for short in EXPECTED_STATES}
    assert {short: s.state if s else None for short, s in shown.items()} == EXPECTED_STATES
    assert shown["light.fill_light_left"].attributes["brightness"] == 255
    assert shown["select.exhaust_fan_speed"].attributes["options"] == ["75", "90", "100"]
    assert shown["select.flame_alarm_sensitivity"].attributes["options"] == ["low", "high"]


async def test_firmware_can_be_installed_when_enabled(hass: HomeAssistant) -> None:
    """With firmware updates enabled, the X1's update entity offers Install."""
    from homeassistant.components.update import UpdateEntityFeature

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title="xTool X1",
        data={
            "host": HOST, "serial_number": SERIAL, "device_name": "xTool_X1_000000",
            "firmware_version": FIRMWARE, "laser_power_watts": 0,
            "model_key": "X1_V2", "pairing_token": "test-token",
        },
        options={"enable_firmware_updates": True},
    )
    entry.add_to_hass(hass)
    with patch.object(X1, "protocol_class", FakeX1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        features = hass.states.get(entity_id("update.firmware_update")).attributes["supported_features"]
        assert features & UpdateEntityFeature.INSTALL
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_the_device_page(hass: HomeAssistant, x1) -> None:
    from homeassistant.helpers import device_registry as dr

    entry, _ = x1
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    device = next(d for d in devices if (DOMAIN, SERIAL) in d.identifiers)
    assert (device.manufacturer, device.sw_version) == ("xTool", FIRMWARE)


async def test_the_poll_reads_every_value() -> None:
    protocol = _protocol()
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert (state.status, state.task_id) == (XtoolStatus.IDLE, TASK_ID)
    assert (state.cover_open, state.machine_lock) == (False, True)
    assert (state.position_x, state.position_y) == (0.0, 0.0)
    # ``top`` is not one of Studio's lights
    assert (state.fill_light_left, state.fill_light_right, state.fill_light_near) == (100, 100, 0)
    assert (state.feeder_installed, state.feeder_front_blocked, state.feeder_rear_blocked) == (True, False, False)
    assert (state.diode_laser_installed, state.laser_backpack, state.inkjet_module_installed) == (True, "none", False)
    assert (state.wifi_signal, state.alarm_present) == (-55, False)
    assert (state.smoking_fan_duration, state.exhaust_fan_speed, state.flame_sensitivity) == (20, 750, 3)
    assert (state.working_seconds, state.standby_seconds, state.session_count) == (4734, 18022, 13)
    # The settings are read with Studio's key list
    assert ("GET", "/v1/platform/device/config", None, {
        "kv": ["smokeFanTimeout", "smokeFanSpeed", "beepEnable", "flameSensitivity", "focusDetectControlEnable"],
    }) in protocol.sent
    assert protocol._latest["beep_enabled_v2"] is True


async def test_the_slow_reads_run_every_sixth_poll() -> None:
    protocol = _protocol()
    for _ in range(6):
        await protocol.poll_state(XtoolDeviceState())
    urls = [url for _, url, _, _ in protocol.sent]
    assert urls.count("/v1/project/peripheral/lid-status") == 6
    assert urls.count("/v1/project/peripheral/fill-light") == 1


@pytest.mark.parametrize(("backpack", "shown"), [
    ("RED_30W", "fiber_30w"), ("RED_60W", "mopa_60w"), ("UV", "uv_5w"), ("UV_RED_60W", "uv_mopa"),
])
async def test_laser_backpacks(backpack: str, shown: str) -> None:
    protocol = _protocol()
    protocol.replies[("GET", "/v1/project/peripheral/laserbag-info")] = {"exist": True, "type": backpack}
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert state.laser_backpack == shown


async def test_active_alarms_show_on_the_alarm_sensor() -> None:
    protocol = _protocol()
    protocol.replies[("GET", "/v1/project/alarm/records")] = {
        "alarms-list": [{"code": "0x0401", "level": "ERROR"}], "alarms-record": [],
    }
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert state.alarm_present is True


# --- Status and pushes ----------------------------------------------------


@pytest.mark.parametrize(("mode", "status"), [
    ("Initial", XtoolStatus.INITIALIZING),
    ("Idle", XtoolStatus.IDLE),
    ("Busy", XtoolStatus.WORKING_API),
    ("Measure", XtoolStatus.MEASURING),
    ("Autowork", XtoolStatus.PROCESSING),
    ("WorkReady", XtoolStatus.PROCESSING_READY),
    ("WorkPlay", XtoolStatus.PROCESSING),
    ("WorkPause", XtoolStatus.PAUSED),
    ("Sleep", XtoolStatus.SLEEPING),
    ("Upgrade", XtoolStatus.FIRMWARE_UPDATE),
    ("Network", XtoolStatus.WIFI_SETUP),
    ("Error", XtoolStatus.ERROR_LIMIT),
])
def test_status_from_the_state_push(mode: str, status: XtoolStatus) -> None:
    protocol = _protocol()
    protocol._dispatch_push(_report("/v1/platform/device/state", {"mode": mode, "taskId": "T-1"}))
    assert protocol._latest["status"] is status
    assert protocol._latest["task_id"] == "T-1"


def test_waiting_for_the_pairing_button_is_idle() -> None:
    """The X1 reports SecureConfirm while it waits for its button; Studio counts it as not busy."""
    protocol = _protocol()
    protocol._dispatch_push(SECURE_CONFIRM_REPORT)
    assert protocol._latest["status"] is XtoolStatus.IDLE
    protocol._dispatch_push(KEY_NOTICE)
    protocol._dispatch_push(STATE_REPORT)
    assert protocol._latest["status"] is XtoolStatus.IDLE


def test_lid_and_safety_key_pushes() -> None:
    protocol = _protocol()
    protocol._dispatch_push(LID_OPENED_REPORT)
    protocol._dispatch_push(_report("/v1/project/peripheral/usbkey", {"state": False}))
    assert (protocol._latest["cover_open"], protocol._latest["machine_lock"]) == (True, False)
    protocol._dispatch_push(LID_CLOSED_REPORT)
    assert protocol._latest["cover_open"] is False


async def test_the_cover_follows_the_lid_at_once(hass: HomeAssistant, x1) -> None:
    """Opened and closed on the X1: the report shows without a poll."""
    _, protocol = x1
    protocol._dispatch_event(LID_OPENED_REPORT)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("binary_sensor.cover_open")).state == "on"
    protocol._dispatch_event(LID_CLOSED_REPORT)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("binary_sensor.cover_open")).state == "off"


def test_fill_light_push_changes_only_its_light() -> None:
    protocol = _protocol()
    protocol._latest.update(fill_light_left=100, fill_light_right=100)
    protocol._dispatch_push(FILL_LIGHT_REPORT)
    assert (protocol._latest["fill_light_left"], protocol._latest["fill_light_right"]) == (0, 100)


def test_feeder_sensor_pushes() -> None:
    protocol = _protocol()
    protocol._dispatch_push(_report("/v1/project/device/feeder-sensor", {"frontSensor": "block", "backSensor": "unblock"}))
    assert (protocol._latest["feeder_front_blocked"], protocol._latest["feeder_rear_blocked"]) == (True, False)
    protocol._dispatch_push(_notice("/v1/project/device/feeder-sensor", info={"backSensor": "block"}))
    assert (protocol._latest["feeder_front_blocked"], protocol._latest["feeder_rear_blocked"]) == (True, True)


@pytest.mark.parametrize(("action", "kind"), [("start", "started"), ("cancel", "cancelled"), ("finish", "finished")])
def test_job_events_from_the_process_notices(action: str, kind: str) -> None:
    protocol = _protocol()
    protocol._dispatch_push(_notice("/v1/platform/device/process", content={"action": action, "taskId": "T-7"}))
    assert protocol._pending_events == [("job", kind, {"task_id": "T-7"})]
    assert protocol._latest["task_id"] == "T-7"
    # The same notice again is the same event
    protocol._dispatch_push(_notice("/v1/platform/device/process", content={"action": action, "taskId": "T-7"}))
    assert len(protocol._pending_events) == 1


@pytest.mark.parametrize("method", ["NOTIFY", "NOTIFY-RECORD"])
def test_notices_count_whatever_the_method(method: str) -> None:
    """Studio routes a push by its shape: a list holds notices."""
    protocol = _protocol()
    notice = _notice("/v1/platform/device/process", content={"action": "start", "taskId": "T-8"})
    protocol._dispatch_push({**notice, "method": method})
    assert protocol._pending_events == [("job", "started", {"task_id": "T-8"})]


def test_a_process_event_in_an_object() -> None:
    """Studio's handleEventFromObject: an event path in an object, with its content."""
    protocol = _protocol()
    protocol._dispatch_push(_report("/v1/platform/device/process", {"content": {"action": "finish", "taskId": "T-9"}}))
    assert protocol._pending_events == [("job", "finished", {"task_id": "T-9"})]


async def test_the_finished_jobs_time_from_the_statistics() -> None:
    """The X1 reports no time while a job runs; ``singleTime`` is the finished job's."""
    protocol = _protocol()
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert state.last_job_time_seconds == 0
    protocol._dispatch_push(_notice("/v1/platform/device/process", content={"action": "finish", "taskId": "T-7"}))
    protocol.replies[("GET", "/v1/project/process/statistics")] = {
        "count": 14, "singleTime": 95, "standbyTime": 18022, "totalTime": 4829,
    }
    await protocol.poll_state(state)
    assert (state.task_time, state.last_job_time_seconds) == (95, 95)


def test_other_process_notices_fire_no_event() -> None:
    protocol = _protocol()
    for action in ("ready", "pausing", "pause", "resume"):
        protocol._dispatch_push(_notice("/v1/platform/device/process", content={"action": action, "taskId": "T-7"}))
    protocol._dispatch_push(KEY_NOTICE)
    assert protocol._pending_events == []


# --- Controls: what Studio sends ---------------------------------------


@pytest.mark.parametrize(("domain", "service", "short", "data", "sent"), [
    ("light", "turn_off", "light.fill_light_left", {},
     ("PUT", "/v1/project/peripheral/fill-light", {"name": "left"}, {"brightness": 0})),
    ("light", "turn_on", "light.fill_light_right", {"brightness": 128},
     ("PUT", "/v1/project/peripheral/fill-light", {"name": "right"}, {"brightness": 50})),
    # The close-up light: tenths of a percent, at most Studio's 50 %
    ("light", "turn_on", "light.fill_light_near", {},
     ("PUT", "/v1/project/peripheral/fill-light", {"name": "near"}, {"brightness": 500})),
    ("light", "turn_on", "light.fill_light_near", {"brightness": 51},
     ("PUT", "/v1/project/peripheral/fill-light", {"name": "near"}, {"brightness": 200})),
    ("light", "turn_on", "light.fill_light_near", {"brightness": 255},
     ("PUT", "/v1/project/peripheral/fill-light", {"name": "near"}, {"brightness": 500})),
    ("select", "select_option", "select.exhaust_fan_speed", {"option": "90"},
     ("PUT", "/v1/platform/device/config", None, {"smokeFanSpeed": 900})),
    ("select", "select_option", "select.flame_alarm_sensitivity", {"option": "low"},
     ("PUT", "/v1/platform/device/config", None, {"flameSensitivity": 1})),
    ("switch", "turn_off", "switch.beep_enable", {},
     ("PUT", "/v1/platform/device/config", None, {"beepEnable": False})),
    ("switch", "turn_off", "switch.trial_run_check", {},
     ("PUT", "/v1/platform/device/config", None, {"focusDetectControlEnable": False})),
    ("button", "press", "button.feeder_release", {},
     ("POST", "/v1/project/peripheral/feeder-home", None, None)),
    ("number", "set_value", "number.smoking_fan_duration", {"value": 60},
     ("PUT", "/v1/platform/device/config", None, {"smokeFanTimeout": 60})),
    ("button", "press", "button.pause_job", {},
     ("POST", "/v1/project/device/control", {"action": "PAUSE"}, None)),
    ("button", "press", "button.resume_job", {},
     ("POST", "/v1/project/device/control", {"action": "RESUME"}, None)),
    ("button", "press", "button.cancel_job", {},
     ("POST", "/v1/project/device/control", {"action": "CANCEL"}, None)),
])
async def test_controls_send_what_studio_sends(hass: HomeAssistant, x1, domain, service, short, data, sent) -> None:
    _, protocol = x1
    protocol.sent.clear()
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id(short), **data}, blocking=True)
    assert sent in protocol.sent


async def test_a_light_shows_its_new_value(hass: HomeAssistant, x1) -> None:
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: entity_id("light.fill_light_near"), "brightness": 51}, blocking=True,
    )
    state = hass.states.get(entity_id("light.fill_light_near"))
    assert (state.state, state.attributes["brightness"]) == ("on", 51)


# --- Accessories --------------------------------------------------------


def _accessory_state(hass: HomeAssistant, platform: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
    return hass.states.get(entity_id) if entity_id else None


async def test_the_accessories_show_what_they_report(hass: HomeAssistant, x1) -> None:
    shown = {
        (platform, key): (state.state if (state := _accessory_state(hass, platform, key)) else None)
        for platform, key in EXPECTED_ACCESSORY_STATES
    }
    assert shown == EXPECTED_ACCESSORY_STATES


async def test_the_accessories_firmware(hass: HomeAssistant, x1) -> None:
    """Their update entities show the firmware they report."""
    shown = {
        key: _accessory_state(hass, "update", key).attributes["installed_version"]
        for key in (
            f"accessory_purifier_{AP2_SERIAL}_firmware",
            f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_firmware",
        )
    }
    assert shown == {
        f"accessory_purifier_{AP2_SERIAL}_firmware": "V40.212.007.4528.01 B03",
        f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_firmware": "40.223.004.5222.01.B02",
    }


async def test_accessories_are_read_by_id_as_studio_does(hass: HomeAssistant, x1) -> None:
    _, protocol = x1
    commands = {(params["id"], data["command"]) for method, url, params, data in protocol.sent
                if url == "/v1/platform/accessories/control"}
    # The two connected accessories with a definition, not the unconnected
    # ones; the Bluetooth module (71) only for its paired list
    assert commands == {(69, "M9033"), (82, "M9033"), (71, "M9098")}
    # Read only: nothing is written to them
    assert all(method != "POST" or url != "/v1/platform/accessories/control" or data["command"] in ("M9033", "M9098")
               for method, url, params, data in protocol.sent)


async def test_a_fire_box_report_shows_at_once(hass: HomeAssistant, x1) -> None:
    """The Fire Safety Set 2's own report (about every 2 s) updates it without a poll."""
    _, protocol = x1
    spraying = ("binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_spraying")
    message = FIRE_BOX_REPORT["data"]["/v1/project/accessory/message"]["message"]
    report = {**FIRE_BOX_REPORT, "data": {"/v1/project/accessory/message": {
        "dev_id": 82, "message": message.replace(" J0 S0 G3", " J1 S8 G1"),
    }}}
    protocol._dispatch_event(report)
    await hass.async_block_till_done()
    assert _accessory_state(hass, *spraying).state == "on"
    assert _accessory_state(hass, "binary_sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_gas_low").state == "on"
    assert _accessory_state(hass, "sensor", f"accessory_safetyfireboxpro_{FIRE_BOX_SERIAL}_gas_level").state == "1"


@pytest.mark.parametrize(("code", "shown", "running"), [
    ("C0", "auto", "off"), ("A1", "1", "on"), ("A2", "2", "on"), ("A3", "3", "on"), ("A4", "4", "on"),
    ("A0", "off", "off"),
])
async def test_the_ap2_level_shows_at_once(hass: HomeAssistant, x1, code: str, shown: str, running: str) -> None:
    """Set on the AP2 itself (A = manual, C = Auto): its report shows the level without a poll."""
    _, protocol = x1
    protocol._dispatch_event(AP2_REPORTS[code])
    await hass.async_block_till_done()
    assert _accessory_state(hass, "sensor", f"accessory_purifier_{AP2_SERIAL}_gear").state == shown
    assert _accessory_state(hass, "select", f"accessory_purifier_{AP2_SERIAL}_level_select").state == shown
    assert _accessory_state(hass, "binary_sensor", f"accessory_purifier_{AP2_SERIAL}_running").state == running


@pytest.mark.parametrize(("code", "gear", "running"), [
    ("C0", "auto", False), ("C2", "auto", True), ("C5", "auto", True), ("C-1", "auto", False),
    ("A0", "off", False), ("A3", "3", True),
])
def test_purifier_level_codes(code: str, gear: str, running: bool) -> None:
    fields = parse_purifier_info(f"V40.212.007.4528.01 B03 {code} D0 H98 I99 J100 K100 L100 S0")
    assert (fields["gear"], fields["running"]) == (gear, running)


def test_other_purifier_gears_stay_as_reported() -> None:
    fields = parse_purifier_info("V40.212.007.4528.01 B03 2 H98 I99 J100 K100 L100")
    assert fields["gear"] == "2"
    assert "running" not in fields


@pytest.mark.parametrize(("option", "command"), [
    ("off", "M9039 A0"), ("1", "M9039 A1"), ("4", "M9039 A4"), ("auto", "M9039 C-1"),
])
async def test_the_ap2_level_is_set_as_studio_sets_it(hass: HomeAssistant, x1, option: str, command: str) -> None:
    _, protocol = x1
    protocol.sent.clear()
    entity = er.async_get(hass).async_get_entity_id(
        "select", DOMAIN, f"{SERIAL}_accessory_purifier_{AP2_SERIAL}_level_select",
    )
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: entity, "option": option}, blocking=True,
    )
    assert ("POST", "/v1/platform/accessories/control", {"id": 69}, {"command": command}) in protocol.sent


async def test_the_purifier_report_is_left_to_the_poll(hass: HomeAssistant, x1) -> None:
    """The AP2 reports M9039, not its info M-code: it does not change the filters."""
    _, protocol = x1
    protocol._dispatch_event({"type": "request", "method": "REPORT", "data": {
        "/v1/project/accessory/message": {"dev_id": 69, "message": "M9039 C2 D0 H10 I10 J10 K10 L10 S0"},
    }})
    await hass.async_block_till_done()
    assert _accessory_state(hass, "sensor", f"accessory_purifier_{AP2_SERIAL}_filter_pre").state == "98.0"


async def test_a_fire_alarm_fires_the_fire_warning(hass: HomeAssistant, x1) -> None:
    _, protocol = x1
    protocol._dispatch_event({"type": "request", "method": "NOTIFY", "data": [{
        "name": "/v1/platform/device/alarm", "level": "ERROR",
        "info": [{"info": {"code": 1001, "message": "fire"}, "level": "ERROR"}],
    }]})
    await hass.async_block_till_done()
    state = hass.states.get(entity_id("event.fire_warning"))
    assert state.attributes["event_type"] == "triggered"
    assert hass.states.get(entity_id("binary_sensor.alarm")).state == "on"


def test_other_alarms_fire_no_fire_warning() -> None:
    protocol = _protocol()
    protocol._dispatch_push(_notice("/v1/platform/device/alarm", info=[{"info": {"code": 5019}, "level": "WARNING"}]))
    assert protocol._pending_events == []


# --- The Fire Safety Set 2's M9033 -----------------------------------------


def test_fire_box_report() -> None:
    assert parse_fire_box_info('A40.223.004.5222.01.B02 J0 S0 G3 T410 W1190 E:"SN1"') == {
        "version": "40.223.004.5222.01.B02", "sn": "SN1",
        "cylinder_installed": True, "gas_level": 3, "gas_remaining": 410,
        "spraying": False, "gas_low": False, "drive_fault": False, "calibration_needed": False,
    }


@pytest.mark.parametrize(("report", "fields"), [
    ("A40.223 J1 S0 G2 T300", {"spraying": True, "gas_level": 2}),
    ("A40.223 J0 S4 G-1 T0", {"cylinder_installed": False, "gas_level": 0}),
    # Studio: bit 4 of S means no cylinder, whatever G says
    ("A40.223 J0 S4 G3 T410", {"cylinder_installed": False, "gas_level": 0}),
    ("A40.223 J0 S8 G0 T20", {"gas_low": True, "cylinder_installed": True, "gas_level": 0}),
    ("A40.223 J0 S16 G3 T410", {"drive_fault": True, "gas_low": False}),
    ("A40.223 J0 S40 G3 T410", {"calibration_needed": True, "gas_low": True, "drive_fault": False}),
])
def test_fire_box_states(report: str, fields: dict) -> None:
    parsed = parse_fire_box_info(report)
    assert {key: parsed[key] for key in fields} == fields


# --- Feeder controls (Studio's feeder panel) --------------------------------


@pytest.mark.parametrize(("thickness", "material", "distance"), [
    (10, "rigid", -21), (3, "flexible", -26), (0, "rigid", -31), (68.9, "flexible", 39.9),
])
async def test_feeder_clamp_as_studio_presses(
    hass: HomeAssistant, x1, thickness: float, material: str, distance: float,
) -> None:
    """Studio's feederPress: distance -(29 + hardness - thickness), hardness 2 rigid, 0 flexible."""
    from homeassistant.helpers import device_registry as dr

    entry, protocol = x1
    device = next(
        d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if (DOMAIN, SERIAL) in d.identifiers
    )
    protocol.sent.clear()
    await hass.services.async_call(
        DOMAIN, "feeder_clamp",
        {"device_id": device.id, "thickness": thickness, "material": material}, blocking=True,
    )
    assert protocol.sent == [
        ("POST", "/v1/project/peripheral/feeder-press", None, {"distance": distance, "speed": 4}),
    ]


@pytest.mark.parametrize(("latest", "reason"), [
    ({"status": XtoolStatus.PROCESSING}, "the laser is not idle"),
    ({"feeder_installed": False}, "no feeder is fitted"),
])
async def test_the_feeder_moves_only_as_studio_lets_it(
    hass: HomeAssistant, x1, latest: dict, reason: str,
) -> None:
    from homeassistant.exceptions import HomeAssistantError

    _, protocol = x1
    protocol._latest.update(latest)
    protocol.sent.clear()
    with pytest.raises(HomeAssistantError, match=reason):
        await hass.services.async_call(
            "button", "press", {ATTR_ENTITY_ID: entity_id("button.feeder_release")}, blocking=True,
        )
    assert not any("feeder" in url for _, url, _, _ in protocol.sent)


# --- Bluetooth accessories: Studio's accessory window ------------------------


def _bluetooth_module(protocol, found_after: int | None, comes_back_by_itself: bool = False):
    """The X1's Bluetooth module with the AP2 paired but not connected.

    The AP2 shows up in the found list after ``found_after`` reads (never
    when None); a connect then makes it connected.
    """
    from tests.models.x1_capture import AP2_MAC

    commands: list[str] = []
    module = {"connected": False, "found_reads": 0}

    async def accessory_command(accessory_id: int, mcode: str) -> str | None:
        assert accessory_id == 71
        commands.append(mcode)
        if mcode == "M9098":
            if comes_back_by_itself and len(commands) > 3:
                module["connected"] = True
            return f"0,{AP2_MAC},45736000,{int(module['connected'])};"
        if mcode == "M9092 T5000":
            module["found_reads"] += 1
            if found_after is not None and module["found_reads"] > found_after:
                return f"0,{AP2_MAC},45736000;"
            return "none"
        if mcode == f"M9093 A{AP2_MAC} B1":
            module["connected"] = True
        return "OK"

    protocol.accessory_command = accessory_command
    return commands


async def test_a_paired_accessory_is_connected_as_studio_does(monkeypatch) -> None:
    """Scan on, connect once it shows up, scan off: Studio's accessory window."""
    from custom_components.xtool.protocols.ws_v2 import protocol_x1
    from tests.models.x1_capture import AP2_MAC

    monkeypatch.setattr(protocol_x1, "BLUETOOTH_POLL_SECONDS", 0)
    protocol = _protocol()
    commands = _bluetooth_module(protocol, found_after=2)
    assert await protocol.reconnect_bluetooth_accessories() == (1, 1)
    assert commands[1] == "M9091 E1 D180" and commands[-1] == "M9091 E0"
    assert commands.count(f"M9093 A{AP2_MAC} B1") == 1
    assert protocol._latest["bluetooth_accessories_disconnected"] == 0


async def test_an_accessory_that_comes_back_by_itself_is_not_connected_again(monkeypatch) -> None:
    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "BLUETOOTH_POLL_SECONDS", 0)
    protocol = _protocol()
    commands = _bluetooth_module(protocol, found_after=None, comes_back_by_itself=True)
    assert await protocol.reconnect_bluetooth_accessories() == (1, 1)
    assert not any(command.startswith("M9093") for command in commands)


async def test_an_accessory_that_does_not_show_up(monkeypatch) -> None:
    """Not in pairing mode: the search ends, the scan goes off again."""
    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "BLUETOOTH_POLL_SECONDS", 0)
    monkeypatch.setattr(protocol_x1, "BLUETOOTH_SEARCH_SECONDS", 0.05)
    protocol = _protocol()
    commands = _bluetooth_module(protocol, found_after=None)
    assert await protocol.reconnect_bluetooth_accessories() == (1, 0)
    assert commands[-1] == "M9091 E0"
    assert protocol._latest["bluetooth_accessories_disconnected"] == 1


async def test_nothing_to_reconnect_starts_no_scan() -> None:
    protocol = _protocol()
    assert await protocol.reconnect_bluetooth_accessories() == (0, 0)
    assert not any(data and "M9091" in data.get("command", "") for _, _, _, data in protocol.sent)


async def test_the_reconnect_button_only_while_an_accessory_is_not_connected(hass: HomeAssistant, x1) -> None:
    """The slow poll reads the paired list; the button follows it."""
    from tests.models.x1_capture import AP2_MAC

    entry, protocol = x1
    button = entity_id("button.reconnect_bluetooth_accessories")
    assert hass.states.get(button).state == "unavailable"
    protocol.accessory_replies[(71, "M9098")] = {"result": f"M9098 0,{AP2_MAC},45736000,0;"}
    protocol._x1_poll_counter = 0  # the next poll is a slow one
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(button).state != "unavailable"


async def test_the_reconnect_button_says_what_to_do_when_nothing_shows_up(hass: HomeAssistant, x1, monkeypatch) -> None:
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "BLUETOOTH_POLL_SECONDS", 0)
    monkeypatch.setattr(protocol_x1, "BLUETOOTH_SEARCH_SECONDS", 0.05)
    entry, protocol = x1
    _bluetooth_module(protocol, found_after=None)
    protocol._latest["bluetooth_accessories_disconnected"] = 1
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError) as raised:
        await hass.services.async_call(
            "button", "press", {ATTR_ENTITY_ID: entity_id("button.reconnect_bluetooth_accessories")}, blocking=True,
        )
    assert raised.value.translation_key == "bluetooth_accessory_not_found"


# --- Firmware: Studio's upload and update --------------------------------


class _UploadingX1:
    """The X1's side of an upload: pulls the file in windows, checks the MD5."""

    def __init__(self, protocol, window: int, corrupt: bool = False) -> None:
        self.protocol = protocol
        self.window = window
        self.corrupt = corrupt
        self.received = bytearray()
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.urls: list[str] = []

    def ws_connect(self, url: str, **kwargs):
        self.urls.append(url)
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    def announced(self) -> dict:
        return next(data for _, url, _, data in self.protocol.sent if url == "/v1/filetransfer/upload")

    def start(self) -> None:
        self._request(0)

    def _request(self, offset: int) -> None:
        import aiohttp

        upload = self.announced()
        size = min(self.window, upload["filesize"] - offset)
        payload = bytes([1, upload["channel"]]) + offset.to_bytes(5, "big") + size.to_bytes(3, "big")
        self.incoming.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=_file_frame(payload)))

    async def receive(self):
        return await self.incoming.get()

    async def send_bytes(self, frame: bytes) -> None:
        from custom_components.xtool.protocols.ws_v2 import protocol as ws_v2

        frames, _ = ws_v2._decode_frames(frame)
        for frame_type, payload in frames:
            if frame_type != 33 or payload[0] != 0x81:
                continue  # a ping
            upload = self.announced()
            assert payload[1] == upload["channel"]
            assert int.from_bytes(payload[2:7], "big") == len(self.received)
            self.received += payload[7:]
            if len(self.received) == upload["filesize"]:
                import hashlib

                ok = hashlib.md5(bytes(self.received)).hexdigest() == upload["digestdata"]
                self.protocol._dispatch_push({
                    "type": "request", "method": "PUT", "url": "/v1/filetransfer/finish",
                    "data": {"channel": upload["channel"], "code": 0 if ok and not self.corrupt else -8,
                             "message": "success"},
                })
            elif len(self.received) % self.window == 0:
                self._request(len(self.received))


def _file_frame(payload: bytes) -> bytes:
    from custom_components.xtool.protocols.ws_v2 import protocol as ws_v2

    return ws_v2._encode_frame(payload, protocol_type=33, cal_crc16=False)


async def _upload(protocol, data: bytes, device: _UploadingX1, **kwargs) -> None:
    protocol._session = device
    protocol.replies[("PUT", "/v1/filetransfer/upload")] = {"packetsize": 1000}
    task = asyncio.ensure_future(protocol.upload_file(data, 2, "package.zip", **kwargs))
    while not any(url == "/v1/filetransfer/upload" for _, url, _, _ in protocol.sent):
        await asyncio.sleep(0)
    device.start()
    await task


async def test_the_x1_pulls_an_upload() -> None:
    """Studio's FileUploader: the X1 asks for windows, gets packets, checks the MD5."""
    import hashlib

    protocol = _protocol()
    data = bytes(range(256)) * 30  # 7680 bytes: 4 windows of 2000, 1000-byte packets
    device = _UploadingX1(protocol, window=2000)
    progress: list[float] = []
    await _upload(protocol, data, device, progress_cb=progress.append)
    assert bytes(device.received) == data
    upload = device.announced()
    assert upload["filetype"] == 2 and upload["filename"] == "package.zip"
    assert upload["filesize"] == len(data) and upload["digesttype"] == 1
    assert upload["digestdata"] == hashlib.md5(data).hexdigest()
    assert upload["channel"] != 0
    assert "function=file_stream" in device.urls[0]
    assert progress[-1] == 1.0


async def test_a_failed_poll_keeps_the_connection_while_a_file_goes_up(hass: HomeAssistant, x1) -> None:
    """An X1 writing a firmware package answers late; closing would end the upload."""
    entry, protocol = x1

    async def late(state) -> None:
        raise TimeoutError

    protocol.poll_state = late
    protocol._upload_finish[1] = asyncio.get_running_loop().create_future()
    await entry.runtime_data.async_refresh()
    assert protocol.connected
    protocol._upload_finish.clear()
    await entry.runtime_data.async_refresh()
    assert not protocol.connected


async def test_a_connect_while_the_old_connection_closes_keeps_its_session() -> None:
    """The X1 restarting: a heartbeat timeout closes while a poll connects again."""
    from custom_components.xtool.protocols.ws_v2.protocol_x1 import X1WSV2Protocol

    class Session:
        def __init__(self) -> None:
            self.closed = False
            self.release = asyncio.Event()

        async def close(self) -> None:
            await self.release.wait()
            self.closed = True

    protocol = X1WSV2Protocol(HOST)
    old, new = Session(), Session()
    protocol._session = old
    closing = asyncio.ensure_future(protocol._close_quiet())
    await asyncio.sleep(0)
    protocol._session = new  # what connect() does while the old one closes
    old.release.set()
    await closing
    assert old.closed
    assert protocol._session is new and not new.closed


async def test_an_upload_the_x1_refuses_fails() -> None:
    from custom_components.xtool.protocols.ws_v2.protocol_x1 import UploadFailed

    protocol = _protocol()
    with pytest.raises(UploadFailed, match="MD5 check failed"):
        await _upload(protocol, b"x" * 3000, _UploadingX1(protocol, window=2000, corrupt=True))


async def test_firmware_installs_as_studio_does(monkeypatch) -> None:
    """Upload as package.zip, start with its MD5, wait for the restart and Idle."""
    import hashlib

    from custom_components.xtool.protocols.base import FirmwareFile
    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "RECONNECT_SECONDS", 0.01)
    protocol = _protocol()
    blob = b"firmware package"
    md5 = hashlib.md5(blob).hexdigest()
    uploads = []

    async def upload_file(data, file_type, filename, progress_cb=None):
        uploads.append((data, file_type, filename))

    protocol.upload_file = upload_file
    reply_to_upgrade = protocol.request

    async def request(url, method="GET", **kwargs):
        reply = await reply_to_upgrade(url, method, **kwargs)
        if url == "/v1/platform/device/upgrade":
            # The X1 restarts to install it
            protocol._connected = False
        return reply

    protocol.request = request
    progress: list[float] = []
    await protocol.flash_firmware(
        [FirmwareFile(board_id="xTool-X1-firmware", name="package.zip", url="", md5=md5, file_size=len(blob))],
        [blob], progress_cb=progress.append,
    )
    assert uploads == [(blob, 2, "package.zip")]
    assert ("POST", "/v1/platform/device/upgrade", None, {
        "filename": "package.zip", "fileCheckType": 1, "checksum": md5,
    }) in protocol.sent
    # Back: connected again, and Idle from the state push after the sync
    assert protocol._connected and protocol._latest["status"] is XtoolStatus.IDLE
    assert progress[-1] == 1.0


async def test_a_damaged_download_is_not_uploaded() -> None:
    from custom_components.xtool.protocols.base import FirmwareFile

    protocol = _protocol()
    uploads = []

    async def upload_file(*args, **kwargs):
        uploads.append(args)

    protocol.upload_file = upload_file
    with pytest.raises(RuntimeError, match="MD5"):
        await protocol.flash_firmware(
            [FirmwareFile(board_id="xTool-X1-firmware", name="package.zip", url="", md5="0" * 32, file_size=4)],
            [b"data"],
        )
    assert uploads == []


# --- Accessory firmware: Studio's platform 2.0 path -------------------------


def _accessory_update(protocol, list_replies: list | None = None):
    """The upload recorded; the list answers in turn from ``list_replies``."""
    uploads = []

    async def upload_file(data, file_type, filename, progress_cb=None):
        uploads.append((data, file_type, filename))

    protocol.upload_file = upload_file
    if list_replies is not None:
        replies = iter(list_replies)

        async def platform_accessories():
            return next(replies)

        protocol.platform_accessories = platform_accessories
    return uploads


async def test_accessory_firmware_as_studio_sends_it(monkeypatch) -> None:
    """Upload named by its MD5, start with the accessory id, done at progress 1."""
    import hashlib

    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "ACCESSORY_UPGRADE_POLL_SECONDS", 0.01)
    protocol = _protocol()
    uploads = _accessory_update(protocol, [[]] * 1000)
    blob = b"AP2 firmware"
    md5 = hashlib.md5(blob).hexdigest()
    task = asyncio.ensure_future(protocol.upload_accessory_firmware(
        accessory_type_id="Purifier", blob=blob, md5=md5, filename=f"{md5}.bin",
    ))
    while not any(url == "/v1/platform/accessories/upgrade" for _, url, _, _ in protocol.sent):
        await asyncio.sleep(0)
    for progress in (0.3, 1.0):
        protocol._dispatch_push(_report("/v1/project/accessory/upgrade-progress", {"progress": progress}))
    await asyncio.wait_for(task, 2)
    assert uploads == [(blob, 2, md5)]
    assert ("POST", "/v1/platform/accessories/upgrade", {"id": 69}, {"filename": md5}) in protocol.sent


async def test_accessory_firmware_done_when_it_comes_back(monkeypatch) -> None:
    """Without progress pushes: in its bootloader, then connected again with a version."""
    import hashlib

    from custom_components.xtool.protocols.ws_v2 import protocol_x1

    monkeypatch.setattr(protocol_x1, "ACCESSORY_UPGRADE_POLL_SECONDS", 0.01)
    protocol = _protocol()
    entry = {"dev_id": 82, "status": True, "bootloader_status": False, "version": {"app_version": "40.223.004"}}
    _accessory_update(protocol, [
        [entry],  # not started yet
        [{**entry, "status": False, "bootloader_status": True, "version": {"app_version": ""}}],
        [{**entry, "version": {"app_version": "40.223.005"}}],
    ])
    blob = b"fire box firmware"
    await asyncio.wait_for(protocol.upload_accessory_firmware(
        accessory_type_id="SafetyFireBoxPro", blob=blob, md5=hashlib.md5(blob).hexdigest(), filename="x",
    ), 2)
    assert ("POST", "/v1/platform/accessories/upgrade", {"id": 82},
            {"filename": hashlib.md5(blob).hexdigest()}) in protocol.sent


async def test_a_damaged_accessory_download_is_not_uploaded() -> None:
    protocol = _protocol()
    uploads = _accessory_update(protocol)
    with pytest.raises(RuntimeError, match="MD5"):
        await protocol.upload_accessory_firmware(
            accessory_type_id="Purifier", blob=b"data", md5="0" * 32, filename="x",
        )
    with pytest.raises(NotImplementedError):
        await protocol.upload_accessory_firmware(
            accessory_type_id="AirPump", blob=b"data", md5="8d777f385d3dfec8815d20f7496026dc", filename="x",
        )
    assert uploads == []


# --- Live video: the X1's H.264, handed to Home Assistant's stream ---------

# Access units as the X1 sends them (Annex B): SPS and PPS once, in a
# unit of their own, then IDR slices without them and P slices between;
# the last byte tells equal units apart.
_SPS = b"\x00\x00\x00\x01\x67\x64\x00\x28\x00\x00\x00\x01\x68\xee\x3c\x80"
_IDR = b"\x00\x00\x00\x01\x65\x88\x84\x00"
_P = b"\x00\x00\x00\x01\x41\x9a\x02\x00"
H264 = [_SPS, _IDR, _P + b"\x01", _P + b"\x02", _IDR + b"\x03", _P + b"\x04"]
# The same video as the stream source serves it: every IDR with the SPS and PPS
SERVED = [_SPS + _IDR, _P + b"\x01", _P + b"\x02", _SPS + _IDR + b"\x03", _P + b"\x04"]


def _media_frame(payload: bytes) -> bytes:
    """A ``media_stream`` frame as the X1 sends it: protocol type 34, no payload CRC."""
    from custom_components.xtool.protocols.ws_v2 import protocol as ws_v2

    header = b"\xba\xbe" + len(payload).to_bytes(3, "big") + bytes([0x80 | 34]) + b"\x00\x00"
    return header + ws_v2._crc16(header).to_bytes(2, "big") + payload


class _MediaSocket:
    """Sends its messages; with ``stay_open`` it then waits until closed.
    Keeps what it is sent."""

    def __init__(self, messages: list[bytes], stay_open: bool = False) -> None:
        self._messages = messages
        self._stay_open = stay_open
        self._closed = asyncio.Event()
        self.sent: list[bytes] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def close(self) -> None:
        self._closed.set()

    async def send_bytes(self, data: bytes) -> None:
        self.sent.append(data)

    async def __aiter__(self):
        import aiohttp

        for data in self._messages:
            if self._closed.is_set():
                return
            yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=data)
        if self._stay_open:
            await self._closed.wait()


class _MediaSession:
    """Opens the media socket; its messages are the frames given."""

    def __init__(self, messages: list[bytes], stay_open: bool = False) -> None:
        self.messages = messages
        self.stay_open = stay_open
        self.urls: list[str] = []
        self.sockets: list[_MediaSocket] = []

    def ws_connect(self, url: str, **kwargs) -> _MediaSocket:
        self.urls.append(url)
        self.sockets.append(_MediaSocket(self.messages, self.stay_open))
        return self.sockets[-1]


@pytest.mark.parametrize(("camera", "stream_byte"), [("far", b"\x00"), ("near", b"\x01")])
async def test_live_video_yields_the_h264_the_x1_sends(camera: str, stream_byte: bytes) -> None:
    """Studio's live monitor: camera/live start, the media socket's access units, stop."""
    protocol = _protocol()
    # One frame split over two messages: the frames are put back together
    first = _media_frame(stream_byte + H264[0])
    messages = [first[:7], first[7:], *(_media_frame(stream_byte + unit) for unit in H264[1:])]
    protocol._session = _MediaSession(messages)
    assert [unit async for unit in protocol.live_video(camera)] == H264
    assert "function=media_stream" in protocol._session.urls[0]
    assert [(params, data) for method, url, params, data in protocol.sent if url == "/v1/platform/camera/live"] == [
        ({"name": camera, "action": "start"}, None),
        ({"name": camera, "action": "stop"}, None),
    ]


async def test_the_media_socket_gets_studios_heartbeat() -> None:
    """Studio pings on all three sockets; the X1 closes a media socket that sends
    nothing after about a minute, which ended the live video every minute."""
    import json

    from custom_components.xtool.protocols.ws_v2 import protocol as ws_v2

    protocol = _protocol()
    protocol._session = _MediaSession([_media_frame(b"\x00" + unit) for unit in H264], stay_open=True)
    with patch.object(ws_v2, "WSV2_HEARTBEAT_SECONDS", 0.01):
        video = protocol.live_video("far")
        assert await video.__anext__() == H264[0]
        socket = protocol._session.sockets[0]
        await _until(lambda: len(socket.sent) >= 2)
        frames, _ = ws_v2._decode_frames(socket.sent[0])
        ping = json.loads(frames[0][1])
        assert (ping["url"], ping["transactionId"]) == ("/v1/user/ping", ws_v2.WSV2_PING_TRANSACTION_ID)
        await video.aclose()
        sent = len(socket.sent)
        await asyncio.sleep(0.05)
    # The heartbeat ends with the video
    assert len(socket.sent) == sent


async def test_a_camera_going_live_takes_over() -> None:
    """One camera at a time; as in Studio's live monitor, the newest one goes live (#87)."""
    protocol = _protocol()
    protocol._session = _MediaSession([_media_frame(b"\x00" + unit) for unit in H264], stay_open=True)
    far: list[bytes] = []

    async def watch_far() -> None:
        async for unit in protocol.live_video("far"):
            far.append(unit)

    watching = asyncio.create_task(watch_far())
    await _until(lambda: len(far) == len(H264))
    near = protocol.live_video("near")
    assert await near.__anext__() == H264[0]
    with pytest.raises(LiveVideoTakenOver):
        await watching
    assert [params for _, url, params, _ in protocol.sent if url == "/v1/platform/camera/live"] == [
        {"name": "far", "action": "start"},
        {"name": "far", "action": "stop"},
        {"name": "near", "action": "start"},
    ]
    # The camera that is live already is not opened twice
    with pytest.raises(LiveVideoBusy):
        await protocol.live_video("near").__anext__()
    await near.aclose()


async def test_a_stream_taken_over_says_so(socket_enabled) -> None:
    """Its camera then stops Home Assistant's stream, which would open it again and again."""

    async def taken_over() -> AsyncIterator[bytes]:
        raise LiveVideoTakenOver("far")
        yield b""  # pragma: no cover

    told: list[bool] = []
    source = LiveStreamSource(taken_over, "far camera", on_taken_over=lambda: told.append(True))
    reader, _ = await _connect(source)
    assert await asyncio.wait_for(reader.read(), 2) == b""
    assert told == [True]
    await source.close()


class _Video:
    """A live video the test feeds unit by unit; counts how often it was opened and closed."""

    def __init__(self) -> None:
        self.units: asyncio.Queue[bytes] = asyncio.Queue()
        self.opened = 0
        self.closed = 0

    async def open(self) -> AsyncIterator[bytes]:
        self.opened += 1
        try:
            while True:
                yield await self.units.get()
        finally:
            self.closed += 1


# The stream source is a TCP server on 127.0.0.1, read as Home Assistant's
# stream reads it: these tests open loopback sockets (``socket_enabled``).
async def _connect(source: LiveStreamSource) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    url = await source.url()
    assert url.startswith("tcp://127.0.0.1:")
    return await asyncio.open_connection("127.0.0.1", int(url.rsplit(":", 1)[1]))


async def _until(check, timeout: float = 2.0) -> None:
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.01)


async def test_the_stream_source_sends_every_idr_with_the_sps_and_pps(socket_enabled) -> None:
    """Home Assistant's stream reads the laser's H.264, every IDR with the SPS and PPS
    (go2rtc takes only an SPS as the start of a key frame); it stops when the reader leaves."""
    video = _Video()
    source = LiveStreamSource(video.open, "far camera")
    reader, writer = await _connect(source)
    for unit in H264:
        video.units.put_nowait(unit)
    expected = b"".join(SERVED)
    assert await asyncio.wait_for(reader.readexactly(len(expected)), 2) == expected
    assert (video.opened, source.readers) == (1, 1)
    writer.close()
    await _until(lambda: video.closed == 1)
    assert source.readers == 0
    await source.close()


async def test_a_second_reader_starts_at_a_key_frame(socket_enabled) -> None:
    """One video for every reader; one that joins late skips to the next IDR,
    which comes with the SPS and PPS the laser sent only at the start."""
    video = _Video()
    source = LiveStreamSource(video.open, "far camera")
    first, first_writer = await _connect(source)
    for unit in H264[:3]:
        video.units.put_nowait(unit)
    await asyncio.wait_for(first.readexactly(len(b"".join(SERVED[:2]))), 2)
    second, second_writer = await _connect(source)
    await _until(lambda: source.readers == 2)
    for unit in H264[3:]:
        video.units.put_nowait(unit)
    rest = b"".join(SERVED[2:])
    assert await asyncio.wait_for(first.readexactly(len(rest)), 2) == rest
    # SERVED[2] is a P slice: the second reader starts at the IDR after it
    from_key = b"".join(SERVED[3:])
    assert await asyncio.wait_for(second.readexactly(len(from_key)), 2) == from_key
    assert video.opened == 1
    first_writer.close()
    await _until(lambda: source.readers == 1)
    assert video.closed == 0
    second_writer.close()
    await _until(lambda: video.closed == 1)
    await source.close()


class _OneVideoAtATime(_Video):
    """As the laser and live_video(): the camera's video is refused while
    the last one still stops, which takes a moment."""

    def __init__(self) -> None:
        super().__init__()
        self.running = False

    async def open(self) -> AsyncIterator[bytes]:
        if self.running:
            raise LiveVideoBusy("far")
        self.running = True
        self.opened += 1
        try:
            while True:
                yield await self.units.get()
        finally:
            await asyncio.sleep(0.2)  # camera/live stop
            self.running = False
            self.closed += 1


async def test_a_reader_right_after_the_last_one_gets_the_video(socket_enabled) -> None:
    """A reader that comes while the last one's video still stops gets the
    video once it has stopped, instead of being closed at once."""
    key = _SPS + _IDR  # a key frame, with its SPS and PPS
    video = _OneVideoAtATime()
    source = LiveStreamSource(video.open, "far camera")
    first, first_writer = await _connect(source)
    video.units.put_nowait(key)
    await asyncio.wait_for(first.readexactly(len(key)), 2)
    first_writer.close()
    await _until(lambda: source.readers == 0)
    second, second_writer = await _connect(source)
    await _until(lambda: video.opened == 2)
    video.units.put_nowait(key + b"\x05")
    assert await asyncio.wait_for(second.readexactly(len(key) + 1), 2) == key + b"\x05"
    assert video.closed == 1
    second_writer.close()
    await _until(lambda: video.closed == 2)
    await source.close()


async def test_readers_end_when_the_video_ends(socket_enabled) -> None:
    """The laser gone: the readers are closed and may connect again."""

    async def busy() -> AsyncIterator[bytes]:
        raise ConnectionError("the laser is gone")
        yield b""  # pragma: no cover

    source = LiveStreamSource(busy, "far camera")
    reader, _ = await _connect(source)
    assert await asyncio.wait_for(reader.read(), 2) == b""
    await _until(lambda: source.readers == 0)
    await source.close()


async def test_the_x1_cameras_offer_the_stream(hass: HomeAssistant, x1, socket_enabled) -> None:
    """HLS / WebRTC through Home Assistant's stream, timestamped by the wall clock."""
    from homeassistant.components.camera import CameraEntityFeature

    component = hass.data["entity_components"]["camera"]
    for key in ("camera_far", "camera_near"):
        camera = component.get_entity(er.async_get(hass).async_get_entity_id("camera", DOMAIN, f"{SERIAL}_{key}"))
        assert camera.supported_features & CameraEntityFeature.STREAM
        assert camera.stream_options == {"use_wallclock_as_timestamps": True}
        assert (await camera.stream_source()).startswith("tcp://127.0.0.1:")


def test_only_the_lasers_with_studios_live_monitor_have_live_video() -> None:
    """Studio's live monitor runs on the X1 and the P3 only."""
    assert [model for model in DEVICE_MODELS.values() if model.has_live_video] == [
        DEVICE_MODELS["P3_V2"], X1,
    ]


def _near_photo() -> bytes:
    """A 400 x 300 photo, as the near camera sends it on its side: red in its
    top left corner, the rest blue."""
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (400, 300), (0, 0, 255))
    ImageDraw.Draw(image).rectangle((0, 0, 99, 74), fill=(255, 0, 0))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=95)
    return out.getvalue()


async def test_the_near_camera_photo_is_upright(hass: HomeAssistant, x1) -> None:
    """The close-up camera's sensor lies on its side: its photo is turned a
    quarter counter-clockwise, whole; the far camera's stays as it is."""
    import io
    from unittest.mock import AsyncMock

    from PIL import Image

    _, protocol = x1
    photo = _near_photo()
    protocol.camera_snap = AsyncMock(return_value=photo)
    component = hass.data["entity_components"]["camera"]
    camera = lambda key: component.get_entity(  # noqa: E731
        er.async_get(hass).async_get_entity_id("camera", DOMAIN, f"{SERIAL}_{key}")
    )
    near = Image.open(io.BytesIO(await camera("camera_near").async_camera_image()))
    assert near.size == (300, 400)
    # The top left corner of the photo is now the bottom left one.
    red, _, blue = near.getpixel((10, 390))
    assert red > 200 and blue < 60
    red, _, blue = near.getpixel((10, 10))
    assert red < 60 and blue > 200
    assert await camera("camera_far").async_camera_image() == photo
