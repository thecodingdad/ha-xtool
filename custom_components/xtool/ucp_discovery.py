"""Anonymous UCP identity discovery, as used by xTool Studio for the C1."""

from __future__ import annotations

import asyncio

import aiohttp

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
    """Use Studio's pre-pairing allowlisted ListDevices call, without credentials."""
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as session:
            async with session.post(
                f"https://{host}:{UCP_PORT}{UCP_LIST_DEVICES}",
                json={"limit": 10, "offset": 0},
                headers={"Connect-Protocol-Version": "1"},
                # The certificate names the serial, which is not known yet.
                # Scope this exception to anonymous discovery; keep TLS.
                ssl=False,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return None
                payload = await response.json()
        if isinstance(payload, dict):
            return parse_ucp_identity(payload, host)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        pass
    return None


async def discover_ucp_devices(timeout: float = 5.0) -> list[DiscoveredDevice]:
    """Browse Studio's _ucp._tcp service and confirm each unique IP anonymously."""
    from zeroconf import IPVersion, ServiceStateChange
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

    service_type = "_ucp._tcp.local."
    names: set[str] = set()

    def changed(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Removed:
            names.discard(name)
        else:
            names.add(name)

    zeroconf = None
    browser = None
    try:
        zeroconf = AsyncZeroconf(ip_version=IPVersion.V4Only)
        browser = AsyncServiceBrowser(
            zeroconf.zeroconf, service_type, handlers=[changed],
        )
        await asyncio.sleep(timeout)
        hosts: set[str] = set()
        for name in sorted(names):
            info = AsyncServiceInfo(service_type, name)
            if await info.async_request(zeroconf.zeroconf, int(timeout * 1000)):
                if info.port == UCP_PORT:
                    hosts.update(info.parsed_addresses())
        found = await asyncio.gather(
            *(identify_ucp_host(host, timeout=timeout) for host in sorted(hosts)),
        )
        return [device for device in found if device is not None]
    except OSError:
        return []
    finally:
        if browser is not None:
            await browser.async_cancel()
        if zeroconf is not None:
            await zeroconf.async_close()