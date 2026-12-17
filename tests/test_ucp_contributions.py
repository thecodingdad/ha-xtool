"""Integration boundaries for PR92 plus C1 contributions."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN
from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.base import PairingRequired, XtoolDeviceState
from custom_components.xtool.protocols.ucp.protocol import UcpProtocol
from custom_components.xtool.protocols.ucp.telemetry import read_c1_diagnostics
from custom_components.xtool.protocols.ucp.coordinator import UcpCoordinator

from .models.c1_capture import FakeC1, HOST, SERIAL, TOKEN, WLAN

DIAGNOSTICS = json.loads((Path(__file__).parent / 'models/c1_diagnostics_capture.json').read_text())


async def test_ha_keeps_loaded_material_separate_from_raw_mat_diagnostics(hass):
    """The loaded bit is an explicit synthetic input, not inferred from the mat bits."""
    class LoadedC1(FakeC1):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.capabilities['/sys/device/status/main@1', 'Get']['material_loaded'] = True

    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, title='C1 test', data={
        'host': HOST, 'serial_number': SERIAL, 'model_key': 'C1_UCP',
        'device_name': 'C1 test', 'pairing_token': TOKEN,
    })
    entry.add_to_hass(hass)
    with patch.object(DEVICE_MODELS['C1_UCP'], 'protocol_class', LoadedC1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        try:
            entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            assert len(entities) == 32
            for short, expected in {
                'binary_sensor.material_loaded': 'on',
                'binary_sensor.mat_present': 'on',
                'binary_sensor.material_on_mat': 'off',
                'sensor.inkjet_type': 'pigment',
                'sensor.tool_slot_a': 'inkjet',
                'sensor.tool_slot_b': 'fine_cut_knife',
                'sensor.inkjet_ink_c': '100',
                'sensor.inkjet_ink_m': '100',
                'sensor.inkjet_ink_y': '100',
                'sensor.inkjet_ink_k': '99',
                'sensor.ip_address': WLAN['ip_address'],
            }.items():
                domain, key = short.split('.', 1)
                state = hass.states.get(f'{domain}.xtool_c1_{SERIAL.lower()}_{key}')
                assert state is not None and state.state == expected, short
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


async def test_optional_reads_have_deadlines_and_no_orphans_after_auth_failure():
    active = 0

    class HangingProtocol:
        host = HOST

        async def invoke(self, capability, operation, params):
            nonlocal active
            if capability == '/dev/sensor/mat_presence/main@1':
                raise PairingRequired('synthetic auth failure')
            active += 1
            try:
                await asyncio.Event().wait()
            finally:
                active -= 1

    try:
        with pytest.raises(PairingRequired):
            await asyncio.wait_for(read_c1_diagnostics(HangingProtocol()), timeout=4)
        assert active == 0
    finally:
        # Cancel only this test's deliberately hanging request tasks on RED.
        pending = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()
                   and 'read_c1_diagnostics.<locals>.read' in repr(task.get_coro())]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def test_device_info_does_not_hide_pairing_errors_from_optional_summary():
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    protocol._identity = {'sn': SERIAL, 'deviceName': 'C1 test'}
    protocol._connected = True
    protocol.invoke = AsyncMock(side_effect=PairingRequired('reauth'))
    with pytest.raises(PairingRequired):
        await protocol.get_device_info()


async def test_slow_poll_projects_all_diagnostics_and_clears_failed_reads():
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    for capability, operation, key in (
        ('/dev/sensor/mat_presence/main@1', 'GetStatus', 'mat'),
        ('/dev/printing/head/slot_1@1', 'GetStatus', 'head'),
        ('/dev/printing/head/slot_1@1', 'GetInkjetType', 'type'),
    ):
        protocol.capabilities[capability, operation] = deepcopy(DIAGNOSTICS[key])
    try:
        await protocol.connect()
        state = XtoolDeviceState()
        await protocol.poll_state(state)
        assert state.c1_mat_present is True
        assert state.c1_material_on_mat is False
        assert state.c1_inkjet_type == 'pigment'
        assert state.inkjet_ink_c == 100
        assert state.ip_address == HOST
        del protocol.capabilities['/dev/sensor/mat_presence/main@1', 'GetStatus']
        protocol._poll_counter = 0
        await protocol.poll_state(state)
        assert state.c1_mat_present is state.c1_material_on_mat is None
        assert state.c1_inkjet_type == 'pigment'
    finally:
        await protocol.disconnect()


async def test_wlan_ip_is_fresh_validated_and_cleared_on_bad_updates(hass):
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    protocol.capabilities['/sys/device/summary/main@1', 'Get']['network'].pop('ip')
    protocol.capabilities['/dev/net/wlan/main@1', 'GetStatus']['ip_address'] = '198.51.100.24'
    for capability, operation, key in (
        ('/dev/sensor/mat_presence/main@1', 'GetStatus', 'mat'),
        ('/dev/printing/head/slot_1@1', 'GetStatus', 'head'),
        ('/dev/printing/head/slot_1@1', 'GetInkjetType', 'type'),
    ):
        protocol.capabilities[capability, operation] = deepcopy(DIAGNOSTICS[key])
    try:
        await protocol.connect()
        coordinator = UcpCoordinator(hass, protocol, 'C1 test', SERIAL, '', DEVICE_MODELS['C1_UCP'])
        coordinator._device_info_fetched = True
        await coordinator._async_poll()
        from custom_components.xtool.protocols.ucp.entities import build_ucp_sensors

        ip_sensor = next(entity for entity in build_ucp_sensors(coordinator)
                         if entity.entity_description.key == 'ip_address')
        assert ip_sensor.native_value == '198.51.100.24'

        for bad_address in (None, 'not-an-ip'):
            protocol.capabilities['/dev/net/wlan/main@1', 'GetStatus']['ip_address'] = bad_address
            protocol._poll_counter = 0
            await coordinator._async_poll()
            assert ip_sensor.native_value is None

        protocol.capabilities.pop(('/dev/net/wlan/main@1', 'GetStatus'))
        protocol._poll_counter = 0
        await coordinator._async_poll()
        assert ip_sensor.native_value is None
    finally:
        await protocol.disconnect()


@pytest.mark.parametrize('target', [
    ('/sys/device/status/main@1', 'Get'),
    ('/dev/sensor/lid/main@1', 'GetState'),
    ('/sys/device/summary/main@1', 'Get'),
    ('/core/device/toolhead@1', 'GetStatus'),
    ('/dev/net/wlan/main@1', 'GetStatus'),
    ('/sys/preferences/main@1', 'Get'),
    ('/dev/sensor/mat_presence/main@1', 'GetStatus'),
    ('/dev/printing/head/slot_1@1', 'GetStatus'),
    ('/dev/printing/head/slot_1@1', 'GetInkjetType'),
])
async def test_second_auth_refusal_in_any_getter_reaches_ha_coordinator(hass, target):
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    if target == ('/dev/printing/head/slot_1@1', 'GetStatus'):
        protocol.capabilities['/sys/device/summary/main@1', 'Get']['ink_status']['remaining'] = {}
    await protocol.connect()
    protocol.sent.clear()
    original_invoke = protocol.invoke

    async def expire_at_target(capability, operation, params=None):
        if (capability, operation) == target:
            protocol.refuse_session = 2
        return await original_invoke(capability, operation, params)

    protocol.invoke = expire_at_target
    coordinator = UcpCoordinator(hass, protocol, 'C1 test', SERIAL, '', DEVICE_MODELS['C1_UCP'])
    coordinator._device_info_fetched = True
    coordinator._should_fetch_device_info = lambda: False
    try:
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_poll()
        assert [path for path, _ in protocol.sent].count('/ucp.v1.PairingService/Pair') == 1
    finally:
        await protocol.disconnect()


async def test_second_auth_refusal_in_job_list_reaches_ha_coordinator(hass):
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    await protocol.connect()
    protocol.sent.clear()
    original_post = protocol._post

    async def expire_at_job_list(path, body, auth=True, timeout=10.0):
        if path == '/ucp.v1.JobServiceV2/ListJobs':
            protocol.refuse_session = 2
        return await original_post(path, body, auth, timeout)

    protocol._post = expire_at_job_list
    coordinator = UcpCoordinator(hass, protocol, 'C1 test', SERIAL, '', DEVICE_MODELS['C1_UCP'])
    coordinator._device_info_fetched = True
    coordinator._should_fetch_device_info = lambda: False
    try:
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_poll()
    finally:
        await protocol.disconnect()


@pytest.mark.parametrize('pair_status', [401, 403])
async def test_pair_http_auth_rejection_reaches_coordinator_without_adopting_body(hass, pair_status):
    class PairAuthRejection(FakeC1):
        reject_pair = False
        expire_next_status = False
        rejected_body = {
            'authState': 'AUTH_STATE_TOKEN_AUTHORIZED',
            'token': 'untrusted-permanent-token',
            'sessionToken': 'untrusted-session-token',
        }

        async def _post(self, path, body, auth=True, timeout=10.0):
            if self.reject_pair and path.endswith('/Pair'):
                return pair_status, self.rejected_body
            if self.expire_next_status and path == '/ucp.v1.OrchestratorService/InvokeSync':
                self.expire_next_status = False
                self.refuse_session = 1
            return await super()._post(path, body, auth, timeout)

    protocol = PairAuthRejection(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    await protocol.connect()
    old_session = protocol._session_token
    protocol.reject_pair = True
    protocol.expire_next_status = True
    coordinator = UcpCoordinator(hass, protocol, 'C1 test', SERIAL, '', DEVICE_MODELS['C1_UCP'])
    coordinator._device_info_fetched = True
    coordinator._should_fetch_device_info = lambda: False
    try:
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_poll()
        assert protocol.pairing_token == TOKEN
        assert protocol._session_token == old_session
    finally:
        await protocol.disconnect()


@pytest.mark.parametrize('payload', [{'material_loaded': None}, {'material_loaded': 1}, {'material_loaded': 'false'}])
def test_malformed_primary_material_state_does_not_keep_old_loaded_value(payload):
    protocol = UcpProtocol(HOST)
    protocol._latest['material_loaded'] = True
    protocol._apply_status(payload)
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert state.material_loaded is None


def test_missing_or_invalid_tools_clear_stale_names():
    protocol = UcpProtocol(HOST)
    protocol._latest.update(tool_slot_a='inkjet', tool_slot_b='fine_cut_knife')
    protocol._apply_toolheads({'slots': [
        {'slot_id': 'A', 'installed': False, 'type_name': 'stale'},
        {'slot_id': 'B', 'installed': 'true', 'type_name': 'stale'},
    ]})
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert state.tool_slot_a == 'none'
    assert state.tool_slot_b is None
    protocol._apply_toolheads({})
    protocol.apply_latest_to_state(state)
    assert state.tool_slot_a is state.tool_slot_b is None
