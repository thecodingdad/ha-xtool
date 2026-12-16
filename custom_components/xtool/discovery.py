"""UDP discovery for xTool laser devices on the local network.

Two wire formats coexist on the LAN:

- **V1 (legacy)** — plain JSON `{requestId}` to `255.255.255.255:20000`.
  S1, D-series and any V1-firmware F1/M1/P2 device replies.
- **V2 (encrypted multicast)** — AES-256-CBC encrypted `deviceFind`
  packet to four multicast groups (or two unicast ports for manual
  IP). F1 ≥40.51, F2 family, M1 Ultra, P2S, P3, MetalFab, Apparel
  printer, GS003, GS005 on V2 firmware reply only here.

xTool Studio's `discover-worker.d0392b78.cjs` runs both legs in
parallel — this module mirrors that. See `docs/PROTOCOL.md`,
section "Discovery", for the full wire reference.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import socket
import struct
from dataclasses import dataclass

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import DEFAULT_DEVICE_NAME

_LOGGER = logging.getLogger(__name__)

DISCOVERY_TIMEOUT = 5.0

# --- V1 (legacy plain UDP) ----------------------------------------------

V1_UDP_PORT = 20000
# Studio's discover-worker sends the legacy V1 probe both as
# broadcast (255.255.255.255) AND to this multicast group. Some
# V1 firmware revisions (notably M1 on the 40.18.x line) only
# listen on the multicast group — broadcast goes unanswered.
V1_MULTICAST_GROUP = "224.0.1.77"

_IP_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

# --- V2 (encrypted multicast) -------------------------------------------

V2_MULTICAST_TARGETS: tuple[tuple[str, int, int], ...] = (
    ("224.0.0.251", 5353, 1),    # link-local
    ("224.0.0.252", 5354, 1),    # link-local
    ("239.0.1.251", 25353, 4),   # private
    ("239.0.1.252", 25354, 4),   # private
)
V2_UNICAST_PORTS: tuple[int, ...] = (25353, 25454)
# Studio uses **two** AES-256 keys for V2 discovery:
#   - ``primaryKey`` to encrypt outbound handshakes
#     (``encryptData(jsonData, primaryKey)`` in sendHandshakePackets /
#     sendToIP / sendMulticastForUnicastTarget),
#   - ``commonKey`` to decrypt the device's reply
#     (``decryptData(msg, commonKey)`` in handleMessage).
# Sending with ``commonKey`` fails — the device cannot decrypt it.
# The body's ``data.key`` field stays at ``commonKey`` (it is what we
# tell the device to use when crafting its reply); only the outer
# AES wrapping uses ``primaryKey`` on the outbound leg.
V2_PRIMARY_KEY = b"makeblockmakeblockmakeblock-2025"  # 32 bytes — AES-256
V2_COMMON_KEY = b"makeblocsdbfjssjkkejqbcsdjfbqlla"   # 32 bytes — AES-256
V2_CLIENT_TYPE = "atomnClient"
V2_PROTOCOL_VERSION_FIELD = "1.0"
# Studio's executeSmartRetry: 3 attempts with exponential backoff +
# jitter (delay = 1.5^attempt * BASE_DELAY + random*MAX_JITTER).
# Replays the same encrypted blob — devices that missed the first
# packet (NIC/IGMP timing, brief CPU stall on the laser) catch a
# later one.
V2_RETRY_COUNT = 3
V2_RETRY_BASE_DELAY = 0.1
V2_RETRY_MAX_JITTER = 0.2


@dataclass
class DiscoveredDevice:
    """A discovered xTool device on the network."""

    ip: str
    name: str
    version: str
    # ``"V1"`` or ``"V2"`` — set by the probe that produced the result.
    # ``validate_connection`` short-circuits the port-28900 probe when
    # this is already ``"V2"``.
    protocol_version: str = "V1"
    # Populated by V2 (`deviceSn`); empty for V1 since the legacy reply
    # carries no serial.
    serial_number: str = ""
    # UCP devices (the C1): ListDevices' ``deviceCode``, which names the
    # model even when the device was renamed
    device_code: str = ""


# --- V2 crypto helpers --------------------------------------------------


def _v2_encrypt(plaintext: bytes, key: bytes) -> bytes:
    """AES-256-CBC + PKCS7. Random 16-byte IV prepended to ciphertext."""
    iv = os.urandom(16)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    ciphertext = enc.update(padded) + enc.finalize()
    return iv + ciphertext


def _v2_decrypt(blob: bytes, key: bytes) -> dict | None:
    """Inverse of `_v2_encrypt`. Returns parsed JSON or None on any error."""
    if len(blob) < 32:
        return None
    iv, ciphertext = blob[:16], blob[16:]
    try:
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        dec = cipher.decryptor()
        padded = dec.update(ciphertext) + dec.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        plaintext = unpadder.update(padded) + unpadder.finalize()
        return json.loads(plaintext.decode("utf-8"))
    except Exception:
        return None


def _v2_build_request(request_id: int) -> bytes:
    """Build + encrypt the `deviceFind` handshake payload.

    Outbound encryption uses ``V2_PRIMARY_KEY`` to match Studio's
    ``encryptData(jsonData, primaryKey)`` calls.
    """
    payload = {
        "type": "deviceFind",
        "method": "request",
        "data": {
            "version": V2_PROTOCOL_VERSION_FIELD,
            "clientType": V2_CLIENT_TYPE,
            "requestId": request_id,
            "key": V2_COMMON_KEY.decode("ascii"),
        },
    }
    return _v2_encrypt(json.dumps(payload).encode("utf-8"), V2_PRIMARY_KEY)


def _v2_parse_response(
    payload: dict, expected_request_id: int, source_ip: str,
) -> DiscoveredDevice | None:
    """Validate a decrypted V2 frame and convert to ``DiscoveredDevice``."""
    if not isinstance(payload, dict):
        return None
    if payload.get("type") != "deviceFind" or payload.get("method") != "response":
        return None
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return None
    if data.get("requestId") != expected_request_id:
        return None
    return DiscoveredDevice(
        ip=data.get("deviceIp") or data.get("ip") or source_ip,
        name=data.get("deviceName") or DEFAULT_DEVICE_NAME,
        version=data.get("firmwareVersion") or data.get("version") or "",
        protocol_version="V2",
        serial_number=data.get("deviceSn") or "",
    )


# --- V1 probe ------------------------------------------------------------


def _local_ip_for(target: str) -> str:
    """Best-effort local source IP that routes to ``target``.

    Mirrors what Studio's discover-worker embeds in its discovery
    payload — strict firmware (M1 40.18.x) treats the missing
    ``ip`` field as malformed and drops the request.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((target if "." in target else "8.8.8.8", 1))
        return sock.getsockname()[0]
    except OSError:
        return "0.0.0.0"
    finally:
        sock.close()


async def _probe_v1(
    target: str, timeout: float, broadcast: bool, multicast: bool = False,
) -> list[DiscoveredDevice]:
    """Send legacy plain-JSON UDP probe; collect replies until timeout.

    Studio's payload shape is ``{ip, port, requestId}`` (verified
    against ``discover-worker.d0392b78.cjs``). Some V1 firmware
    revisions accept the request-id-only short form ha-xtool used
    to send, but M1 40.18.x firmware appears strict — it ignores
    payloads without the ``ip`` + ``port`` fields. Mirroring
    Studio's full shape is harmless for older firmware.
    """
    devices: list[DiscoveredDevice] = []
    # The P2 (40.21.x) echoes a requestId only when it fits in 32 bits; a
    # larger one comes back as 0 and the reply would be dropped.
    request_id = random.randint(1, 0x7FFFFFFF)

    loop = asyncio.get_event_loop()
    transport = None

    class _Protocol(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            try:
                text = data.decode()
            except UnicodeDecodeError:
                return
            try:
                response = json.loads(text)
            except json.JSONDecodeError:
                # Studio's parser falls back to treating the body
                # as a bare IP string. Some legacy firmware
                # reportedly responds that way; mirror the
                # fallback so we don't miss them.
                stripped = text.strip()
                if _IP_RE.match(stripped):
                    devices.append(
                        DiscoveredDevice(
                            ip=stripped, name=DEFAULT_DEVICE_NAME,
                            version="", protocol_version="V1",
                        )
                    )
                    _LOGGER.debug(
                        "V1 discovered bare-IP reply from %s", stripped,
                    )
                return
            if response.get("requestId") == request_id and "ip" in response:
                devices.append(
                    DiscoveredDevice(
                        ip=response["ip"],
                        name=response.get("name", DEFAULT_DEVICE_NAME),
                        version=response.get("version", ""),
                        protocol_version="V1",
                    )
                )
                _LOGGER.debug(
                    "V1 discovered %s at %s",
                    response.get("name"), response["ip"],
                )
            elif "ip" in response and not broadcast and not multicast:
                # Unicast probe to a known host — some firmware (P2
                # 40.21.x) replies with requestId 0 instead of
                # echoing the sent value. Accept anyway; cross-talk
                # is not a concern in a unicast exchange.
                devices.append(
                    DiscoveredDevice(
                        ip=response["ip"],
                        name=response.get("name", DEFAULT_DEVICE_NAME),
                        version=response.get("version", ""),
                        protocol_version="V1",
                    )
                )
                _LOGGER.debug(
                    "V1 discovered %s at %s (requestId mismatch, unicast)",
                    response.get("name"), response["ip"],
                )

    try:
        transport, _ = await loop.create_datagram_endpoint(
            _Protocol,
            local_addr=("0.0.0.0", 0),
            allow_broadcast=broadcast,
        )
        local_port = transport.get_extra_info("sockname")[1]
        local_ip = _local_ip_for(target)
        payload = json.dumps({
            "ip": local_ip,
            "port": local_port,
            "requestId": request_id,
        }).encode()
        if multicast:
            sock = transport.get_extra_info("socket")
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
        _LOGGER.debug(
            "V1 probe target=%s broadcast=%s multicast=%s payload=%s",
            target, broadcast, multicast, payload.decode(),
        )
        transport.sendto(payload, (target, V1_UDP_PORT))
        await asyncio.sleep(timeout)
    except OSError as err:
        _LOGGER.debug("V1 UDP probe to %s failed: %s", target, err)
    finally:
        if transport:
            transport.close()

    return devices


# --- V2 probe (encrypted multicast/unicast) -----------------------------


def _make_tx_socket() -> socket.socket | None:
    """TX socket on a random port, used to send + receive unicast replies."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        except OSError:
            pass
        sock.setblocking(False)
        return sock
    except OSError as err:
        _LOGGER.debug("V2 TX socket setup failed: %s", err)
        return None


def _make_rx_socket(group: str, port: int) -> socket.socket | None:
    """RX socket bound to the multicast port and joined to its group.

    Studio's `initReceivers` opens four such sockets (one per multicast
    target). Without binding to the multicast port the kernel never
    delivers the device's reply — that was the v2.2.2 regression.
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # SO_REUSEPORT is Linux-only; ignore on platforms that lack it.
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        sock.bind(("0.0.0.0", port))
        mreq = struct.pack(
            "4sl", socket.inet_aton(group), socket.INADDR_ANY,
        )
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        except OSError:
            pass
        sock.setblocking(False)
        return sock
    except OSError as err:
        _LOGGER.debug(
            "V2 RX socket setup failed for %s:%d: %s", group, port, err,
        )
        return None


async def _probe_v2(
    target: str, timeout: float, broadcast: bool,
) -> list[DiscoveredDevice]:
    """Encrypted V2 discovery — multicast (broadcast) or unicast.

    Broadcast mode: send to all four multicast targets. Unicast mode:
    send to ``target:25353`` and ``target:25454``. Studio opens four
    RX sockets (one per multicast port) plus a TX socket — this mirror
    matches that to ensure multicast replies bound for the well-known
    discovery ports actually reach us.
    """
    devices: list[DiscoveredDevice] = []
    seen: set[str] = set()
    request_id = random.randint(0, 0xFFFFFFFF)
    blob = _v2_build_request(request_id)

    tx_sock = _make_tx_socket()
    if tx_sock is None:
        return devices

    rx_socks: list[socket.socket] = []
    for group, port, _ttl in V2_MULTICAST_TARGETS:
        rx = _make_rx_socket(group, port)
        if rx is not None:
            rx_socks.append(rx)

    loop = asyncio.get_event_loop()

    def _on_message(data: bytes, addr: tuple[str, int]) -> None:
        decoded = _v2_decrypt(data, V2_COMMON_KEY)
        if decoded is None:
            _LOGGER.debug("V2 RX from %s undecodable (%d bytes)", addr, len(data))
            return
        device = _v2_parse_response(decoded, request_id, addr[0])
        if device is None or device.ip in seen:
            return
        seen.add(device.ip)
        devices.append(device)
        _LOGGER.debug(
            "V2 discovered %s at %s (sn=%s, fw=%s)",
            device.name, device.ip, device.serial_number, device.version,
        )

    class _Protocol(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
            _on_message(data, addr)

    transports: list[asyncio.DatagramTransport] = []
    try:
        for sock in [tx_sock, *rx_socks]:
            transport, _ = await loop.create_datagram_endpoint(
                _Protocol, sock=sock,
            )
            transports.append(transport)
        tx_transport = transports[0]
        _LOGGER.debug(
            "V2 probe target=%s broadcast=%s rx_sockets=%d request_id=%s",
            target, broadcast, len(rx_socks), request_id,
        )
        def _send_once() -> None:
            if broadcast:
                for group, port, ttl in V2_MULTICAST_TARGETS:
                    try:
                        tx_sock.setsockopt(
                            socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl,
                        )
                        tx_transport.sendto(blob, (group, port))
                    except OSError as err:
                        _LOGGER.debug(
                            "V2 send to %s:%d failed: %s", group, port, err,
                        )
            else:
                for port in V2_UNICAST_PORTS:
                    try:
                        tx_transport.sendto(blob, (target, port))
                    except OSError as err:
                        _LOGGER.debug(
                            "V2 send to %s:%d failed: %s", target, port, err,
                        )

        deadline = loop.time() + timeout
        for attempt in range(V2_RETRY_COUNT):
            _send_once()
            if attempt < V2_RETRY_COUNT - 1:
                jitter = random.random() * V2_RETRY_MAX_JITTER
                delay = (1.5 ** attempt) * V2_RETRY_BASE_DELAY + jitter
                remaining = deadline - loop.time()
                await asyncio.sleep(min(delay, max(remaining, 0)))
        # Drain remaining time for late replies.
        remaining = deadline - loop.time()
        if remaining > 0:
            await asyncio.sleep(remaining)
    except OSError as err:
        _LOGGER.debug("V2 probe to %s failed: %s", target, err)
    finally:
        for transport in transports:
            try:
                transport.close()
            except Exception:
                pass

    return devices


# --- public API --------------------------------------------------------


def _dedupe(devices: list[DiscoveredDevice]) -> list[DiscoveredDevice]:
    """V2 wins on IP collision (richer fields)."""
    by_ip: dict[str, DiscoveredDevice] = {}
    for dev in devices:
        existing = by_ip.get(dev.ip)
        if existing is None or (
            dev.protocol_version == "V2" and existing.protocol_version != "V2"
        ):
            by_ip[dev.ip] = dev
    return list(by_ip.values())


async def discover_devices(
    timeout: float = DISCOVERY_TIMEOUT,
) -> list[DiscoveredDevice]:
    """Broadcast V1 + V2 discovery in parallel; collect every responder."""
    v1_bcast, v1_mcast, v2 = await asyncio.gather(
        _probe_v1("255.255.255.255", timeout, broadcast=True),
        _probe_v1(V1_MULTICAST_GROUP, timeout, broadcast=False, multicast=True),
        _probe_v2("255.255.255.255", timeout, broadcast=True),
    )
    return _dedupe(v1_bcast + v1_mcast + v2)


async def discover_v1(
    timeout: float = DISCOVERY_TIMEOUT,
) -> list[DiscoveredDevice]:
    """Legacy V1 discovery only, broadcast and multicast.

    The lasers polled over REST (F1, P2, M1, ...) answer this one. Used to
    find a configured laser again at a new address.
    """
    bcast, mcast = await asyncio.gather(
        _probe_v1("255.255.255.255", timeout, broadcast=True),
        _probe_v1(V1_MULTICAST_GROUP, timeout, broadcast=False, multicast=True),
    )
    return _dedupe(bcast + mcast)


async def _probe_ucp(host: str, timeout: float) -> DiscoveredDevice | None:
    """A UCP device (the C1) answers no UDP probe: ask its Connect-RPC port.

    ``ListDevices`` needs no token; it names the device, its code and
    serial number, as Studio's ``probeUcpIdentity`` reads them.
    """
    from .protocols.ucp.protocol import UCP_LIST_DEVICES, UCP_PORT, UcpProtocol

    protocol = UcpProtocol(host)
    try:
        async with asyncio.timeout(timeout):
            status, data = await protocol._post(UCP_LIST_DEVICES, {"limit": 10, "offset": 0}, auth=False)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("No UCP answer from %s:%s: %s", host, UCP_PORT, err)
        return None
    finally:
        await protocol.disconnect()
    devices = data.get("devices") if status == 200 else None
    if not devices:
        return None
    device = (devices[0].get("capability") or {}).get("device") or {}
    return DiscoveredDevice(
        ip=host,
        name=str(device.get("deviceName") or devices[0].get("name") or ""),
        version="",
        protocol_version="UCP",
        serial_number=str(device.get("sn", "")),
        device_code=str(device.get("deviceCode", "")),
    )


async def identify_host(
    host: str, timeout: float = 3.0,
) -> DiscoveredDevice | None:
    """Send unicast V1 + V2 probes in parallel to a single host.

    Returns the first valid reply; V2 wins on tie because the richer
    fields populate the config entry directly. Without a reply, a UCP
    device is asked on its Connect-RPC port.
    """
    v1, v2 = await asyncio.gather(
        _probe_v1(host, timeout, broadcast=False),
        _probe_v2(host, timeout, broadcast=False),
    )
    for dev in v2:
        if dev.ip == host:
            return dev
    if v2:
        return v2[0]
    for dev in v1:
        if dev.ip == host:
            return dev
    if v1:
        return v1[0]
    return await _probe_ucp(host, timeout)
