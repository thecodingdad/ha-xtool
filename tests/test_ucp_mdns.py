"""C1 mDNS discovery augments, rather than replaces, laser discovery."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from zeroconf import ServiceStateChange

from custom_components.xtool.discovery import DiscoveredDevice, discover_devices
from custom_components.xtool.ucp_discovery import discover_ucp_devices, parse_ucp_identity


def test_anonymous_identity_selects_the_c1_not_another_or_incomplete_device():
    def row(code, serial):
        return {"capability": {"device": {"deviceCode": code, "deviceName": "Test", "sn": serial}}}

    result = parse_ucp_identity({"devices": [
        row("OTHER", "SYNTHETIC_OTHER"), row("DQ003", ""), row("DQ003", "MXTESTC10001"),
    ]}, "192.0.2.10")
    assert result is not None
    assert result.device_code == "DQ003"
    assert result.serial_number == "MXTESTC10001"


async def test_broadcast_discovery_finds_the_c1_advertised_twice(hass):
    info = MagicMock(port=23333)
    info.async_request = AsyncMock(return_value=True)
    info.parsed_addresses.return_value = ["192.0.2.10"]
    zc = MagicMock()
    zc.async_close = AsyncMock()
    browser = MagicMock()
    browser.async_cancel = AsyncMock()

    def browse(_zc, service_type, handlers):
        assert service_type == "_ucp._tcp.local."
        for name in ("test-wlan0._ucp._tcp.local.", "host.test._ucp._tcp.local."):
            handlers[0](zeroconf=_zc, service_type=service_type, name=name, state_change=ServiceStateChange.Added)
        return browser

    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"devices": [{"id": "routing-id", "capability": {"device": {
        "deviceCode": "DQ003", "deviceName": "C1 test", "sn": "MXTESTC10001",
    }}}]})
    response.text = AsyncMock(return_value=json.dumps(response.json.return_value))
    post = MagicMock()
    post.__aenter__ = AsyncMock(return_value=response)
    post.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock(closed=False)
    session.post.return_value = post
    session.close = AsyncMock()
    laser = DiscoveredDevice("192.0.2.11", "xTool F1", "", "V2")
    get_instance = AsyncMock(return_value=zc)
    with (
        patch("custom_components.xtool.discovery._probe_v1", AsyncMock(return_value=[])),
        patch("custom_components.xtool.discovery._probe_v2", AsyncMock(return_value=[laser])),
        patch("homeassistant.components.zeroconf.async_get_async_instance", get_instance),
        patch("zeroconf.asyncio.AsyncZeroconf", side_effect=AssertionError("must use HA shared instance")),
        patch("zeroconf.asyncio.AsyncServiceBrowser", side_effect=browse),
        patch("zeroconf.asyncio.AsyncServiceInfo", return_value=info),
        patch("aiohttp.ClientSession", return_value=session),
        patch("custom_components.xtool.protocols.ucp.protocol.get_default_no_verify_context", return_value=MagicMock()),
        patch("asyncio.sleep", AsyncMock()),
    ):
        found = await discover_devices(timeout=0.01, hass=hass)
    assert [(d.ip, d.protocol_version) for d in found] == [(laser.ip, "V2"), ("192.0.2.10", "UCP")]
    assert found[1].serial_number == "MXTESTC10001"
    session.post.assert_called_once()
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert "Authorization" not in session.post.call_args.kwargs["headers"]
    browser.async_cancel.assert_awaited_once()
    get_instance.assert_awaited_once_with(hass)
    zc.async_close.assert_not_awaited()


async def test_missing_multicast_interface_does_not_break_laser_discovery(hass):
    laser = DiscoveredDevice("192.0.2.11", "xTool F1", "", "V2")
    with (
        patch("custom_components.xtool.discovery._probe_v1", AsyncMock(return_value=[])),
        patch("custom_components.xtool.discovery._probe_v2", AsyncMock(return_value=[laser])),
        patch("homeassistant.components.zeroconf.async_get_async_instance", side_effect=OSError("no multicast interface")),
    ):
        assert await discover_devices(timeout=0.01, hass=hass) == [laser]


async def test_cancellation_cancels_owned_browser_without_closing_shared_instance(hass):
    zc = MagicMock()
    zc.async_close = AsyncMock()
    browser = MagicMock()
    browser.async_cancel = AsyncMock()
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    with (
        patch("homeassistant.components.zeroconf.async_get_async_instance", AsyncMock(return_value=zc)),
        patch("zeroconf.asyncio.AsyncServiceBrowser", return_value=browser),
        patch("asyncio.sleep", sleep),
        pytest.raises(asyncio.CancelledError),
    ):
        await discover_ucp_devices(timeout=1, hass=hass)
    browser.async_cancel.assert_awaited_once()
    zc.async_close.assert_not_awaited()


async def test_one_bad_service_resolution_does_not_hide_other_ipv4_c1(hass):
    zc = MagicMock()
    browser = MagicMock()
    browser.async_cancel = AsyncMock()
    first = MagicMock()
    first.async_request = AsyncMock(side_effect=OSError("bad service"))
    second = MagicMock(port=23333)
    second.async_request = AsyncMock(return_value=True)
    second.parsed_addresses.return_value = ["192.0.2.20", "2001:db8::20"]

    def browse(_zc, service_type, handlers):
        for name in ("a._ucp._tcp.local.", "b._ucp._tcp.local."):
            handlers[0](zeroconf=_zc, service_type=service_type, name=name, state_change=ServiceStateChange.Added)
        return browser

    device = DiscoveredDevice("192.0.2.20", "C1", "", "UCP", "MXTESTC10002", "DQ003")
    with (
        patch("homeassistant.components.zeroconf.async_get_async_instance", AsyncMock(return_value=zc)),
        patch("zeroconf.asyncio.AsyncServiceBrowser", side_effect=browse),
        patch("zeroconf.asyncio.AsyncServiceInfo", side_effect=[first, second]),
        patch("custom_components.xtool.ucp_discovery.identify_ucp_host", AsyncMock(return_value=device)) as identify,
        patch("asyncio.sleep", AsyncMock()),
    ):
        assert await discover_ucp_devices(timeout=0.01, hass=hass) == [device]
    identify.assert_awaited_once_with("192.0.2.20", timeout=0.01)
    browser.async_cancel.assert_awaited_once()


async def test_anonymous_identity_uses_the_existing_shared_ucp_probe():
    from custom_components.xtool.ucp_discovery import identify_ucp_host

    device = DiscoveredDevice("192.0.2.20", "C1", "", "UCP", "MXTESTC10002", "DQ003")
    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"devices": []})
    session = MagicMock()
    session.post.return_value.__aenter__.return_value = response
    context = MagicMock()
    context.__aenter__.return_value = session
    with (
        patch("custom_components.xtool.discovery._probe_ucp", AsyncMock(return_value=device)) as probe,
        patch("aiohttp.ClientSession", return_value=context),
    ):
        assert await identify_ucp_host("192.0.2.20", timeout=0.01) is device
    probe.assert_awaited_once_with("192.0.2.20", 0.01)
    session.post.assert_not_called()
