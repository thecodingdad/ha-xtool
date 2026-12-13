"""The xTool C1 (DQ003), as a real C1 behaves.

Built from what a C1 on firmware 1.0.0 answered over UCP (see
c1_capture.py). Job states it did not report while captured (running,
paused, failed) take the captured job's shape with another status.
"""

from __future__ import annotations

import json
import struct
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN, XtoolStatus
from custom_components.xtool.discovery import DiscoveredDevice
from custom_components.xtool.protocols import (
    DEVICE_MODELS,
    VALIDATION_ERROR_PAIRING_REQUIRED,
    VALIDATION_ERROR_UDP_NO_REPLY,
    ConnectionInfo,
    detect_models,
    validate_connection,
)
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ucp.protocol import (
    UcpProtocol,
    UcpRequestError,
    parse_job,
    parse_time,
)
from custom_components.xtool.protocols.ws_v2.protocol import (
    WSV2PairingFailed,
    WSV2PairingRequired,
)

from ..conftest import build_coordinator
from .c1_capture import (
    ANONYMOUS_DEVICES,
    CUT_JOB,
    FIRMWARE,
    HOST,
    NAME,
    PRINT_AND_CUT_JOB,
    READ_MASK,
    SERIAL,
    FakeC1,
)

C1 = DEVICE_MODELS["C1_UCP"]

# The real method: conftest stubs it so no test asks the network.
_IDENTIFY = UcpProtocol.identify

# What the C1 creates, as (platform, key).
EXPECTED_ENTITIES = {
    ("event", "job"),
    ("sensor", "ip_address"),
    ("sensor", "last_job_time"),
    ("sensor", "status"),
    ("sensor", "task_id"),
    ("sensor", "task_progress"),
    ("sensor", "task_time"),
}

# The entities' states after the poll of the captured C1.
EXPECTED_STATES = {
    "sensor.ip_address": HOST,
    "sensor.last_job_time": "195",
    "sensor.status": "idle",
    "sensor.task_progress": "100.0",
    "sensor.task_time": "195",
}


def job(status: str, *, job_id: str = CUT_JOB["jobId"], progress: float = 1, finished: bool = True) -> dict[str, Any]:
    """The captured cut job with another status."""
    raw = {**CUT_JOB, "jobId": job_id, "status": status, "progress": progress}
    if not finished:
        del raw["finishedAt"]
    return raw


def entity_id(short: str) -> str:
    """``sensor.status`` → the C1's entity ID ``sensor.xtool_c1_<serial>_status``."""
    domain, key = short.split(".", 1)
    return f"{domain}.xtool_c1_{SERIAL.lower()}_{key}"


def connected(fake: FakeC1, token: str = "xk_1") -> FakeC1:
    fake.pairing_token = token
    return fake


@pytest.fixture
async def c1(hass: HomeAssistant) -> AsyncIterator[tuple[MockConfigEntry, FakeC1]]:
    """The integration set up against the captured C1."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title=NAME,
        data={
            "host": HOST, "serial_number": SERIAL, "device_name": NAME,
            "firmware_version": FIRMWARE, "laser_power_watts": 0,
            "model_key": "C1_UCP", "pairing_token": "xk_1",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(C1, "protocol_class", FakeC1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, entry.runtime_data.protocol
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


# --- Identity -----------------------------------------------------------


def test_the_c1_is_found_by_its_name() -> None:
    models = detect_models(NAME)
    assert [m.model_id for m in models] == ["C1"]
    assert models[0] is C1
    assert C1.protocol_version == "UCP"
    assert detect_models("DQ003")[0] is C1
    # Other lasers whose name holds "C1" in their id are not taken for one
    assert all(m.model_id != "C1" for m in detect_models("xTool_F1_AC1234"))


async def test_device_info() -> None:
    protocol = connected(FakeC1())
    await protocol.connect()
    info = await protocol.get_device_info()
    assert (info.serial_number, info.device_name, info.main_firmware) == (SERIAL, NAME, FIRMWARE)
    assert protocol.calls[1] == ("DeviceService/ListDevices", {"limit": 10, "readMask": READ_MASK}, True)


async def test_the_c1_names_itself_before_pairing() -> None:
    protocol = FakeC1()
    assert await _IDENTIFY(protocol) == ANONYMOUS_DEVICES["devices"][0]
    assert protocol.calls == [("DeviceService/ListDevices", {"limit": 10, "readMask": READ_MASK}, False)]


@pytest.mark.parametrize("error", [UcpRequestError("x", 404, "not_found"), TimeoutError()])
async def test_an_address_without_ucp_names_nothing(error: Exception) -> None:
    protocol = UcpProtocol(HOST)
    protocol._post = AsyncMock(side_effect=error)  # type: ignore[method-assign]
    assert await _IDENTIFY(protocol) is None


# --- Setup --------------------------------------------------------------


@pytest.mark.parametrize("answered", ["V1", "V2"])
async def test_setup_of_a_discovered_c1_asks_for_the_button(answered: str) -> None:
    found = DiscoveredDevice(ip=HOST, name=NAME, version=FIRMWARE, protocol_version=answered)
    with patch("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=found)):
        assert await validate_connection(HOST) == VALIDATION_ERROR_PAIRING_REQUIRED


async def test_a_c1_without_udp_reply_is_found_over_ucp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=None))
    # No UDP reply, and (conftest) no UCP answer
    assert await validate_connection(HOST) == VALIDATION_ERROR_UDP_NO_REPLY
    monkeypatch.setattr(UcpProtocol, "identify", lambda self: _IDENTIFY(FakeC1(self.host)))
    assert await validate_connection(HOST) == VALIDATION_ERROR_PAIRING_REQUIRED


async def test_setup_pairs_and_stores_the_c1(monkeypatch: pytest.MonkeyPatch) -> None:
    async def pair(self: FakeC1, timeout: float) -> None:
        self._take_tokens(self.pair_reply)

    monkeypatch.setattr(FakeC1, "pair", pair)
    monkeypatch.setattr("custom_components.xtool.protocols.identify_host", AsyncMock(return_value=None))
    monkeypatch.setattr(UcpProtocol, "identify", lambda self: _IDENTIFY(FakeC1(self.host)))
    with patch.object(C1, "protocol_class", FakeC1):
        info = await validate_connection(HOST, pairing_timeout=30)
    assert isinstance(info, ConnectionInfo)
    assert (info.model_id, info.protocol_version) == ("C1", "UCP")
    assert (info.name, info.serial_number, info.firmware_version) == (NAME, SERIAL, FIRMWARE)
    assert info.pairing_token == "xk_1"


# --- Polling ------------------------------------------------------------


def test_times_with_nanoseconds() -> None:
    assert parse_time(CUT_JOB["finishedAt"]) == datetime(2026, 12, 13, 10, 12, 7, 499983, tzinfo=UTC)
    assert parse_time("") is None


def test_a_job_of_two_steps() -> None:
    parsed = parse_job(PRINT_AND_CUT_JOB)
    assert parsed.status == "JOB_SUCCEEDED"
    assert parsed.progress == 100
    assert parsed.started_at is not None and parsed.finished_at is not None


async def test_the_poll_reads_the_newest_job() -> None:
    protocol = connected(FakeC1())
    await protocol.connect()
    state = XtoolDeviceState()
    await protocol.poll_state(state)
    assert state.status is XtoolStatus.IDLE
    assert state.task_id == PRINT_AND_CUT_JOB["jobId"]
    assert state.task_progress == 100
    # Started 11:02:51.8, finished 11:06:07.1: print and cut together
    assert state.task_time == 195
    assert state.last_job_time_seconds == 195
    assert protocol.calls[-1] == ("JobServiceV2/ListJobs", {"limit": 1}, True)


@pytest.mark.parametrize(
    ("device_status", "job_status", "expected"),
    [
        ("DEVICE_STATUS_IDLE", "JOB_SUCCEEDED", XtoolStatus.IDLE),
        ("DEVICE_STATUS_BUSY", "JOB_RUNNING", XtoolStatus.PROCESSING),
        ("DEVICE_STATUS_BUSY", "JOB_PAUSED", XtoolStatus.PAUSED),
        ("DEVICE_STATUS_BUSY", "JOB_SUCCEEDED", XtoolStatus.BUSY),
    ],
)
async def test_status(device_status: str, job_status: str, expected: XtoolStatus) -> None:
    fake = connected(FakeC1())
    fake.device["status"] = device_status
    fake.jobs = [job(job_status, finished=job_status == "JOB_SUCCEEDED")]
    await fake.connect()
    state = XtoolDeviceState()
    await fake.poll_state(state)
    assert state.status is expected


# --- Pairing ------------------------------------------------------------


async def test_no_token_needs_the_button() -> None:
    with pytest.raises(WSV2PairingRequired):
        await connected(FakeC1(), token="").connect()


async def test_a_refused_token_needs_the_button() -> None:
    fake = connected(FakeC1())
    fake.pair_reply = {"authState": "AUTH_STATE_WAITING_BUTTON_CONFIRM"}
    with pytest.raises(WSV2PairingRequired):
        await fake.connect()


async def test_pairing_with_the_button() -> None:
    fake = connected(FakeC1(), token="")
    fake.pair_reply = {"authState": "AUTH_STATE_WAITING_BUTTON_CONFIRM"}
    stored: list[str] = []
    fake.on_pairing_token = stored.append
    fake._watch_pairing = AsyncMock(  # type: ignore[method-assign]
        return_value={"authState": "AUTH_STATE_TOKEN_AUTHORIZED", "token": "xk_2", "sessionToken": "xks_2"}
    )
    await fake.pair(30)
    assert fake.connected
    assert stored == ["xk_2"]
    assert fake.calls[0] == ("PairingService/Pair", {"client_info": "HomeAssistant"}, False)


async def test_pairing_times_out() -> None:
    fake = connected(FakeC1(), token="")
    fake.pair_reply = {"authState": "AUTH_STATE_WAITING_BUTTON_CONFIRM"}
    fake._watch_pairing = AsyncMock(return_value={"authState": "AUTH_STATE_TIMEOUT"})  # type: ignore[method-assign]
    with pytest.raises(WSV2PairingFailed) as err:
        await fake.pair(30)
    assert err.value.reason == "timeout"


async def test_a_lapsed_session_is_renewed() -> None:
    fake = connected(FakeC1())
    await fake.connect()
    fake.expired = True
    await fake.get_device_info()
    pairs = [c for c in fake.calls if c[0] == "PairingService/Pair"]
    assert len(pairs) == 2
    assert pairs[1][1]["token"] == "xk_1"


async def test_watch_pairing_reads_the_stream() -> None:
    def frame(message: dict[str, Any], flags: int = 0) -> bytes:
        payload = json.dumps(message).encode()
        return bytes([flags]) + struct.pack(">I", len(payload)) + payload

    chunks = [
        frame({"authState": "AUTH_STATE_WAITING_BUTTON_CONFIRM"}),
        frame({"authState": "AUTH_STATE_TOKEN_AUTHORIZED", "token": "xk_3", "sessionToken": "xks_3"}),
    ]

    class Content:
        async def iter_any(self):
            for chunk in chunks:
                yield chunk

    response = MagicMock(status=200, content=Content())
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock()
    session.post = MagicMock(return_value=context)
    protocol = UcpProtocol(HOST)
    protocol._session = session
    reply = await protocol._watch_pairing()
    assert reply["token"] == "xk_3"


# --- Job events ---------------------------------------------------------


def _coordinator(hass: HomeAssistant) -> tuple[Any, list[tuple[str, str, dict[str, Any]]]]:
    coordinator = build_coordinator(hass, C1)
    events: list[tuple[str, str, dict[str, Any]]] = []
    coordinator._emit_event = lambda kind, event, attrs=None: events.append((kind, event, attrs or {}))
    return coordinator, events


def test_a_job_that_ended_before_the_first_poll_is_not_announced(hass: HomeAssistant) -> None:
    coordinator, events = _coordinator(hass)
    coordinator._emit_job_events(parse_job(CUT_JOB))
    assert events == []


def test_job_events(hass: HomeAssistant) -> None:
    coordinator, events = _coordinator(hass)
    coordinator._emit_job_events(parse_job(CUT_JOB))
    for status in ("JOB_RUNNING", "JOB_PAUSED", "JOB_RUNNING", "JOB_RUNNING", "JOB_SUCCEEDED"):
        coordinator._emit_job_events(parse_job(job(status, job_id="new", finished=status == "JOB_SUCCEEDED")))
    assert [e[1] for e in events] == ["started", "paused", "resumed", "finished"]
    assert all(e[2]["task_id"] == "new" for e in events)


def test_a_short_job_between_two_polls_is_announced_finished(hass: HomeAssistant) -> None:
    coordinator, events = _coordinator(hass)
    coordinator._emit_job_events(parse_job(CUT_JOB))
    coordinator._emit_job_events(parse_job(PRINT_AND_CUT_JOB))
    assert [e[1] for e in events] == ["finished"]


def test_a_failed_job_carries_its_error(hass: HomeAssistant) -> None:
    coordinator, events = _coordinator(hass)
    coordinator._emit_job_events(None)
    failed = job("JOB_FAILED", job_id="bad")
    failed["error"] = {"domain": "motion", "code": "E1001"}
    coordinator._emit_job_events(parse_job(failed))
    assert events == [("job", "failed", {"task_id": "bad", "error_code": "E1001"})]


# --- Entities and their states -----------------------------------------


async def test_the_c1_creates_its_entities(hass: HomeAssistant, c1) -> None:
    entry, _ = c1
    registry = er.async_get(hass)
    created = {
        (e.domain, e.unique_id.removeprefix(f"{SERIAL}_"))
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert created == EXPECTED_ENTITIES
    assert registry.async_get(entity_id("sensor.task_id")).disabled_by is not None


async def test_the_entities_show_what_the_c1_reports(hass: HomeAssistant, c1) -> None:
    shown = {short: hass.states.get(entity_id(short)) for short in EXPECTED_STATES}
    assert {short: s.state if s else None for short, s in shown.items()} == EXPECTED_STATES


async def test_the_device_page(hass: HomeAssistant, c1) -> None:
    from homeassistant.helpers import device_registry as dr

    entry, _ = c1
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    device = next(d for d in devices if (DOMAIN, SERIAL) in d.identifiers)
    assert (device.manufacturer, device.model, device.sw_version) == ("xTool", "xTool C1", FIRMWARE)
