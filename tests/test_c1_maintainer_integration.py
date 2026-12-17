"""Maintainer-requested production-path C1 regressions."""
from typing import Any, cast
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.xtool.const import DOMAIN
from custom_components.xtool.protocols import DEVICE_MODELS
from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ucp.protocol import UcpProtocol

from .models.c1_capture import FakeC1, HOST, SERIAL, SUMMARY, TOKEN


def test_omitted_material_loaded_keeps_current_known_state():
    protocol = UcpProtocol(HOST)
    protocol._latest['material_loaded'] = True
    protocol._apply_status({'mode': 'idle'})
    state = XtoolDeviceState()
    protocol.apply_latest_to_state(state)
    assert state.material_loaded is True
    protocol._apply_status({'material_loaded': False})
    protocol.apply_latest_to_state(state)
    assert state.material_loaded is False


async def test_current_summary_ink_reaches_ha_when_head_status_is_unavailable(hass):
    class HeadUnavailable(FakeC1):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.capabilities.pop(('/dev/printing/head/slot_1@1', 'GetStatus'))

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title='xTool C1',
        data={'host': HOST, 'serial_number': SERIAL, 'device_name': 'xTool C1',
              'model_key': 'C1_UCP', 'pairing_token': TOKEN},
    )
    entry.add_to_hass(hass)
    try:
        with patch.object(DEVICE_MODELS['C1_UCP'], 'protocol_class', HeadUnavailable):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            for color in ('c', 'm', 'y', 'k'):
                state = hass.states.get(f'sensor.xtool_c1_{SERIAL.lower()}_inkjet_ink_{color}')
                assert state is not None
                assert state.state == str(round(cast(dict[str, Any], SUMMARY)['ink_status']['remaining'][color]['pct']))
                assert state.attributes['unit_of_measurement'] == '%'
                assert state.attributes['state_class'] == 'measurement'
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(('summary_ip', 'wlan_ip', 'expected'), [
    ('198.51.100.14', '203.0.113.7', '198.51.100.14'),
    ('not-an-address', '203.0.113.7', '203.0.113.7'),
    (None, None, 'unknown'),
])
async def test_summary_ip_precedence_reaches_the_ha_entity(hass, summary_ip, wlan_ip, expected):
    class Addresses(FakeC1):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.capabilities[('/sys/device/summary/main@1', 'Get')]['network'] = {'ip': summary_ip}
            self.capabilities[('/dev/net/wlan/main@1', 'GetStatus')]['ip_address'] = wlan_ip

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, title='xTool C1',
        data={'host': HOST, 'serial_number': SERIAL, 'device_name': 'xTool C1',
              'model_key': 'C1_UCP', 'pairing_token': TOKEN},
    )
    entry.add_to_hass(hass)
    try:
        with patch.object(DEVICE_MODELS['C1_UCP'], 'protocol_class', Addresses):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            state = hass.states.get(f'sensor.xtool_c1_{SERIAL.lower()}_ip_address')
            assert state is not None
            assert state.state == expected
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize('bad_percent', [float('nan'), float('inf'), 'bad-percent', True])
async def test_invalid_summary_percent_uses_head_without_breaking_the_poll(bad_percent):
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    protocol.capabilities['/sys/device/summary/main@1', 'Get']['ink_status']['remaining']['c']['pct'] = bad_percent
    try:
        await protocol.connect()
        await protocol.get_device_info()
        state = XtoolDeviceState()
        await protocol.poll_state(state)
        assert state.inkjet_ink_c == 96
        assert state.material_loaded is False
    finally:
        await protocol.disconnect()


def test_rejected_tool_label_logs_reason_without_logging_its_value(caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger='custom_components.xtool.protocols.ucp.protocol')
    secret_marker = 'synthetic-private-activation-marker'
    protocol = UcpProtocol(HOST)
    protocol._apply_toolheads({'slots': [
        {'slot_id': 'A', 'installed': True, 'type_name': secret_marker + 'x' * 256},
    ]})
    assert protocol._latest['tool_slot_a'] is None
    assert 'tool_slot_a' in caplog.text and 'too_long' in caplog.text
    assert secret_marker not in caplog.text
