"""C1 mDNS discovery augments, rather than replaces, laser discovery."""

from unittest.mock import AsyncMock, MagicMock, patch

from zeroconf import ServiceStateChange

from custom_components.xtool.discovery import DiscoveredDevice, discover_devices
from custom_components.xtool.ucp_discovery import parse_ucp_identity


def test_anonymous_identity_selects_the_c1_not_another_or_incomplete_device():
    def row(code, serial):
        return {"capability": {"device": {"deviceCode": code, "deviceName": "Test", "sn": serial}}}

    result = parse_ucp_identity({"devices": [
        row("OTHER", "SYNTHETIC_OTHER"), row("DQ003", ""), row("DQ003", "MXTESTC10001"),
    ]}, "192.0.2.10")
    assert result is not None
    assert result.device_code == "DQ003"
    assert result.serial_number == "MXTESTC10001"


async def test_broadcast_discovery_finds_the_c1_advertised_twice():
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
            handlers[0](_zc, service_type, name, ServiceStateChange.Added)
        return browser

    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"devices": [{"id": "routing-id", "capability": {"device": {
        "deviceCode": "DQ003", "deviceName": "C1 test", "sn": "MXTESTC10001",
    }}}]})
    post = MagicMock()
    post.__aenter__ = AsyncMock(return_value=response)
    post.__aexit__ = AsyncMock(return_value=None)
    session = MagicMock()
    session.post.return_value = post
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=None)
    laser = DiscoveredDevice("192.0.2.11", "xTool F1", "", "V2")
    with (
        patch("custom_components.xtool.discovery._probe_v1", AsyncMock(return_value=[])),
        patch("custom_components.xtool.discovery._probe_v2", AsyncMock(return_value=[laser])),
        patch("zeroconf.asyncio.AsyncZeroconf", return_value=zc),
        patch("zeroconf.asyncio.AsyncServiceBrowser", side_effect=browse),
        patch("zeroconf.asyncio.AsyncServiceInfo", return_value=info),
        patch("aiohttp.ClientSession", return_value=context),
        patch("asyncio.sleep", AsyncMock()),
    ):
        found = await discover_devices(timeout=0.01)
    assert [(d.ip, d.protocol_version) for d in found] == [(laser.ip, "V2"), ("192.0.2.10", "UCP")]
    assert found[1].serial_number == "MXTESTC10001"
    session.post.assert_called_once()
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert "Authorization" not in session.post.call_args.kwargs["headers"]
    browser.async_cancel.assert_awaited_once()
    zc.async_close.assert_awaited_once()


async def test_missing_multicast_interface_does_not_break_laser_discovery():
    laser = DiscoveredDevice("192.0.2.11", "xTool F1", "", "V2")
    with (
        patch("custom_components.xtool.discovery._probe_v1", AsyncMock(return_value=[])),
        patch("custom_components.xtool.discovery._probe_v2", AsyncMock(return_value=[laser])),
        patch("zeroconf.asyncio.AsyncZeroconf", side_effect=OSError("no multicast interface")),
    ):
        assert await discover_devices(timeout=0.01) == [laser]
