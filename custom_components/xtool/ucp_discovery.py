"""Anonymous UCP identity discovery, as used by xTool Studio for the C1."""

from __future__ import annotations

import asyncio

from .discovery import DiscoveredDevice

UCP_PORT = 23333
UCP_LIST_DEVICES = "/ucp.v1.DeviceService/ListDevices"


def parse_ucp_identity(payload: dict, host: str) -> DiscoveredDevice | None:
    """Read the physical identity, never substituting a UCP instance id for SN."""
    devices = payload.get("devices")
    if not isinstance(devices, list):
        return None
    for row in devices:
        if not isinstance(row, dict):
            continue
        capability = row.get("capability")
        if not isinstance(capability, dict):
            continue
        device = capability.get("device")
        if not isinstance(device, dict):
            continue
        code = device.get("deviceCode")
        serial = device.get("sn")
        name = device.get("deviceName")
        if not all(isinstance(value, str) and value for value in (code, serial, name)):
            continue
        if code != "DQ003":
            continue
        return DiscoveredDevice(
            ip=host,
            name=name,
            version="",
            protocol_version="UCP",
            serial_number=serial,
            device_code=code,
        )
    return None


async def identify_ucp_host(host: str, timeout: float = 3.0) -> DiscoveredDevice | None:
    """Use the same anonymous UCP identity probe as manual-IP discovery."""
    from .discovery import _probe_ucp

    return await _probe_ucp(host, timeout)


async def discover_ucp_devices(
    timeout: float = 5.0,
    hass=None,
) -> list[DiscoveredDevice]:
    """Browse Studio's _ucp._tcp service and confirm each unique IPv4 host."""
    from homeassistant.components.zeroconf import async_get_async_instance
    from zeroconf import ServiceStateChange
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

    service_type = "_ucp._tcp.local."
    names: set[str] = set()

    def changed(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Removed:
            names.discard(name)
        else:
            names.add(name)

    browser = None
    try:
        zeroconf = await async_get_async_instance(hass)
        browser = AsyncServiceBrowser(
            zeroconf.zeroconf, service_type, handlers=[changed],
        )
        await asyncio.sleep(timeout)
        hosts: set[str] = set()
        for name in sorted(names):
            info = AsyncServiceInfo(service_type, name)
            try:
                resolved = await info.async_request(zeroconf.zeroconf, int(timeout * 1000))
            except Exception:  # noqa: BLE001 - one bad advertisement must not hide others
                continue
            if resolved and info.port == UCP_PORT:
                hosts.update(address for address in info.parsed_addresses() if _is_ipv4(address))
        found = await asyncio.gather(
            *(identify_ucp_host(host, timeout=timeout) for host in sorted(hosts)),
            return_exceptions=True,
        )
        return [device for device in found if isinstance(device, DiscoveredDevice)]
    except OSError:
        return []
    finally:
        if browser is not None:
            await browser.async_cancel()
        # Home Assistant owns the shared AsyncZeroconf instance.


def _is_ipv4(address: str) -> bool:
    """The UCP URL builder currently supports IPv4 literals only."""
    import ipaddress

    try:
        return ipaddress.ip_address(address).version == 4
    except ValueError:
        return False