"""xTool V2 protocol — TLS WebSocket-tunneled REST API.

The V2 firmware on F1 (≥40.51), F1 Ultra V2, F2 family, M1 Ultra, P2S,
P3, MetalFab and Apparel Printer replaces the legacy port-8080 HTTP REST
transport with a TLS WebSocket on port 28900 carrying a JSON
request/response API plus unsolicited push events. The same wire
protocol is used by all V2 devices — only the device's firmware bundle
varies.

Three concurrent WebSocket connections share the same `id` (timestamp)
query parameter:

- ``function=instruction`` — JSON request/response API + broadcast push
  events.
- ``function=file_stream`` — binary file uploads (G-code, firmware
  package, log archives).
- ``function=media_stream`` — camera / live-preview frames.

Frame envelopes (best-effort reverse-engineered from the xTool Studio
v3.70.90 extension bundles; the live wire format is not publicly
documented):

Request::

    {
      "url": "/v1/device/runtime-infos",
      "method": "GET",
      "requestId": "<unique>",
      "params": {...},
      "data": {...}
    }

Response::

    {
      "requestId": "<same>",
      "code": 0,
      "data": <object>,
      "msg": "ok"
    }

Push event::

    {
      "url": "/work/mode",
      "data": {"module": "STATUS_CONTROLLER",
                "type":   "MODE_CHANGE",
                "info":   {...}},
      "timestamp": 1700000000000
    }

If the live wire shape diverges from these assumptions, override
``_encode_request`` / ``_decode_response`` rather than rewriting the
loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import math
import ssl
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import aiohttp
from homeassistant.util.ssl import get_default_no_verify_context

from ...const import XtoolStatus
from .. import tool_heads
from .live_video import LiveVideoTakenOver
from ..base import (
    DeviceInfo,
    FirmwareFile,
    LaserInfo,
    XtoolDeviceState,
    XtoolProtocol,
)


WSV2_PORT = 28900
WSV2_PATH = "/websocket"
# Studio defaults observed in atomm-sharedworker.esm.*.js. Heartbeat
# interval matches the worker's ``heartbeatInterval ?? 3e3``; pong
# timeout matches ``heartbeatTimeout ?? 11e3``.
WSV2_HEARTBEAT_SECONDS = 3.0
WSV2_HEARTBEAT_TIMEOUT = 11.0
# Studio's CommandExecutor uses ``commandTimeout ?? 1e4`` = 10 s as
# the default for every execCmd call (including parity). Matching this
# avoids cutting off slow first-responses while the device's TLS
# stack + parity validator warm up.
WSV2_REQUEST_TIMEOUT = 10.0
WSV2_FILE_UPLOAD_TIMEOUT = 600.0
# First-message handshake. Studio's worker stamps every connection with
# this ``socketFirstMessageCode`` (default ``bWFrZWJsb2NrLXh0b29s`` =
# base64 of ``makeblock-xtool``) inside a /v1/user/parity request and
# closes the WS if it isn't acknowledged. ``userUuid`` defaults to
# ``mk-guest`` for guest sessions.
WSV2_FIRST_MESSAGE_USER_KEY = "bWFrZWJsb2NrLXh0b29s"
WSV2_USER_UUID = "mk-guest"
WSV2_FIRST_MESSAGE_TIMEOUT = 10.0
# Pairing (Studio 1.10 ParityService). Parity answers 406 when the
# device wants a button press; the client then polls auth-status once
# per second until the device returns the permanent token (code 0) or
# gives up (410). 409 / 503 mean the pairing flow is blocked.
WSV2_PATH_AUTH_STATUS = "/v1/user/auth-status"
WSV2_AUTH_STATUS_TIMEOUT = 20.0
WSV2_PAIRING_REQUIRED = 406
WSV2_PAIRING_TIMED_OUT = 410
WSV2_PAIRING_BLOCKED = (409, 503)
# While a device waits for its button to pair another client (the mode
# SecureConfirm, the P3's P_SECURE_CONFIRM), a request from a connected
# client ends that pairing: an O1 answered the other client's auth-status
# poll "503 device is busy" 20 ms after a poll. So nothing is asked then
# (the heartbeat is fine) until the device reports another mode, or for
# at most this long (it waits 15 s for the button).
WSV2_SECURE_CONFIRM_MODES = frozenset({"SECURECONFIRM", "P_SECURE_CONFIRM"})
WSV2_SECURE_CONFIRM_SECONDS = 20.0
# Heartbeat ping uses a fixed transactionId (0xFFE6 in Studio's
# HEART_MESSAGE_ID constant) so the user-request rotation can skip it.
WSV2_PING_TRANSACTION_ID = 65510
# Studio's generateTransactionId rotates a uint16-ish counter — we
# wrap below the ping id to keep the two pools disjoint.
WSV2_TRANSACTION_ID_WRAP = 65500
# Shared client-session id. The instruction, file_stream and
# media_stream sockets must all present the SAME ``id`` query
# parameter (see module docstring) — V2 firmware binds a pending
# file-transfer channel to the client session that requested it.
# A fresh uuid4 per socket makes the file_stream connection look
# like an unrelated client, so FILE_DATA is never delivered and
# the device eventually reports ``-7 transfer timeout``.
_CLIENT_SESSION_ID = uuid.uuid4()

# Frame-format constants (Studio's MessageEncoder.encodeFrame /
# MessageParser.extractCompletePackets, both gated by
# ``dataStream: true``). All V2 instruction-channel traffic is wrapped
# in a 10-byte CRC-protected envelope; raw JSON over a TEXT frame is
# silently dropped by the device.
WSV2_FRAME_HEADER = bytes([0xBA, 0xBE])
WSV2_PROTOCOL_JSON = 4
WSV2_PROTOCOL_BUFFER = 5
# Studio's ``bl.FILE_TRANSFER`` frame code — the file_stream WS
# carries the sliding-window file-transfer packets under this
# protocol type. Payload is a binary FILE_REQUEST / FILE_DATA
# packet, not a JSON envelope.
WSV2_PROTOCOL_FILE_TRANSFER = 33
# Studio's ``MEDIA_STREAM`` frame code: the frames of the media_stream
# socket, each one stream byte and then H.264 (Annex B).
WSV2_PROTOCOL_MEDIA_STREAM = 34
WSV2_PATH_CAMERA_LIVE = "/v1/platform/camera/live"
# How long a camera going live waits for the one it takes over to stop
LIVE_TAKEOVER_SECONDS = 5.0
# Photos of the P3's near / upside cameras, by stream name (Studio's P3)
WSV2_PATH_CAMERA_IMAGE = "/v1/camera/image"

# --- Studio file-transfer constants (verified against Studio v1.7.23
# ``main.e_TJj9fA.js`` — ``Iv/Lv/Rv/zv/Bv/Vv/Wv`` blocks). ------------
# Binary packet opcodes carried in the FILE_TRANSFER payload.
WSV2_FILE_OP_REQUEST = 1     # ``zv.FILE_REQUEST`` — client → device
WSV2_FILE_OP_DATA = 129      # ``zv.FILE_DATA`` — device → client
# Fixed packet-header sizes.
WSV2_FILE_REQUEST_HEADER = 10  # ``Bv.FILE_REQUEST_HEADER``
WSV2_FILE_DATA_HEADER = 7      # ``Bv.FILE_DATA_HEADER``
# Digest type for the initial handshake — MD5 = 1 matches Studio's
# ``Vv.MD5``. Firmware only accepts this value on M2 firmware
# ``40.141.010.01.ht03``; SHA variants exist in Studio's enum but
# are not documented as functional.
WSV2_FILE_DIGEST_MD5 = 1
# Default window and packet sizes (Studio's ``Iv`` = 5 MiB window,
# ``Lv`` = 1 MiB packet). The firmware may echo a smaller
# ``packetsize`` in the handshake reply — respect whichever is
# smaller.
WSV2_FILE_DEFAULT_WINDOW = 5 * 1024 * 1024
WSV2_FILE_DEFAULT_PACKET = 1 * 1024 * 1024
# Channel IDs are single-byte (Studio ``Rv.MAX_CHANNEL``). The
# integration reuses a monotonic counter modulo 256; simultaneous
# downloads pick distinct channel slots.
WSV2_FILE_MAX_CHANNEL = 255
# CRC-16/ARC (poly 0x8005 reflected, init 0, no xorout) — table-driven
# implementation matching Studio's ``crc16_default``.
_CRC16_TABLE = [
    0x0000, 0xC0C1, 0xC181, 0x0140, 0xC301, 0x03C0, 0x0280, 0xC241,
    0xC601, 0x06C0, 0x0780, 0xC741, 0x0500, 0xC5C1, 0xC481, 0x0440,
    0xCC01, 0x0CC0, 0x0D80, 0xCD41, 0x0F00, 0xCFC1, 0xCE81, 0x0E40,
    0x0A00, 0xCAC1, 0xCB81, 0x0B40, 0xC901, 0x09C0, 0x0880, 0xC841,
    0xD801, 0x18C0, 0x1980, 0xD941, 0x1B00, 0xDBC1, 0xDA81, 0x1A40,
    0x1E00, 0xDEC1, 0xDF81, 0x1F40, 0xDD01, 0x1DC0, 0x1C80, 0xDC41,
    0x1400, 0xD4C1, 0xD581, 0x1540, 0xD701, 0x17C0, 0x1680, 0xD641,
    0xD201, 0x12C0, 0x1380, 0xD341, 0x1100, 0xD1C1, 0xD081, 0x1040,
    0xF001, 0x30C0, 0x3180, 0xF141, 0x3300, 0xF3C1, 0xF281, 0x3240,
    0x3600, 0xF6C1, 0xF781, 0x3740, 0xF501, 0x35C0, 0x3480, 0xF441,
    0x3C00, 0xFCC1, 0xFD81, 0x3D40, 0xFF01, 0x3FC0, 0x3E80, 0xFE41,
    0xFA01, 0x3AC0, 0x3B80, 0xFB41, 0x3900, 0xF9C1, 0xF881, 0x3840,
    0x2800, 0xE8C1, 0xE981, 0x2940, 0xEB01, 0x2BC0, 0x2A80, 0xEA41,
    0xEE01, 0x2EC0, 0x2F80, 0xEF41, 0x2D00, 0xEDC1, 0xEC81, 0x2C40,
    0xE401, 0x24C0, 0x2580, 0xE541, 0x2700, 0xE7C1, 0xE681, 0x2640,
    0x2200, 0xE2C1, 0xE381, 0x2340, 0xE101, 0x21C0, 0x2080, 0xE041,
    0xA001, 0x60C0, 0x6180, 0xA141, 0x6300, 0xA3C1, 0xA281, 0x6240,
    0x6600, 0xA6C1, 0xA781, 0x6740, 0xA501, 0x65C0, 0x6480, 0xA441,
    0x6C00, 0xACC1, 0xAD81, 0x6D40, 0xAF01, 0x6FC0, 0x6E80, 0xAE41,
    0xAA01, 0x6AC0, 0x6B80, 0xAB41, 0x6900, 0xA9C1, 0xA881, 0x6840,
    0x7800, 0xB8C1, 0xB981, 0x7940, 0xBB01, 0x7BC0, 0x7A80, 0xBA41,
    0xBE01, 0x7EC0, 0x7F80, 0xBF41, 0x7D00, 0xBDC1, 0xBC81, 0x7C40,
    0xB401, 0x74C0, 0x7580, 0xB541, 0x7700, 0xB7C1, 0xB681, 0x7640,
    0x7200, 0xB2C1, 0xB381, 0x7340, 0xB101, 0x71C0, 0x7080, 0xB041,
    0x5000, 0x90C1, 0x9181, 0x5140, 0x9301, 0x53C0, 0x5280, 0x9241,
    0x9601, 0x56C0, 0x5780, 0x9741, 0x5500, 0x95C1, 0x9481, 0x5440,
    0x9C01, 0x5CC0, 0x5D80, 0x9D41, 0x5F00, 0x9FC1, 0x9E81, 0x5E40,
    0x5A00, 0x9AC1, 0x9B81, 0x5B40, 0x9901, 0x59C0, 0x5880, 0x9841,
    0x8801, 0x48C0, 0x4980, 0x8941, 0x4B00, 0x8BC1, 0x8A81, 0x4A40,
    0x4E00, 0x8EC1, 0x8F81, 0x4F40, 0x8D01, 0x4DC0, 0x4C80, 0x8C41,
    0x4400, 0x84C1, 0x8581, 0x4540, 0x8701, 0x47C0, 0x4680, 0x8641,
    0x8201, 0x42C0, 0x4380, 0x8341, 0x4100, 0x81C1, 0x8081, 0x4040,
]


def _json_compact(obj: Any) -> str:
    """Serialize JSON the same way ``JSON.stringify`` does — no spaces.

    Studio's ``execCmd`` calls ``JSON.stringify(payload)`` which yields
    a compact form (`{"a":1,"b":2}`). Python's default ``json.dumps``
    inserts spaces around separators. The bytes on the wire matter
    because:

    - The frame's payload-CRC is computed over our exact bytes;
    - V2 firmware's JSON parser is unknown — match Studio byte-for-byte
      to remove one variable from the protocol-handshake hunt.
    """
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _crc16(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = (_CRC16_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)) & 0xFFFF
    return crc


def _encode_frame(
    payload: bytes,
    protocol_type: int = WSV2_PROTOCOL_JSON,
    cal_crc16: bool = True,
) -> bytes:
    """Wrap a JSON payload in Studio's V2 framing envelope.

    Layout (10-byte header + payload):

    ::

        bytes 0-1   : 0xBA 0xBE                   (FRAME_HEADER magic)
        bytes 2-4   : payload length, big-endian  (3 bytes)
        byte  5     : protocol_type (low 7 bits); bit 7 = 0 → CRC on,
                                                   bit 7 = 1 → CRC off
        bytes 6-7   : CRC-16/ARC of payload, big-endian
                       (zeroed when ``cal_crc16 = False``)
        bytes 8-9   : CRC-16/ARC of bytes 0-7,  big-endian (header CRC)
        bytes 10-…  : payload bytes

    Studio's ``FileDownloader.requestNextDataPacket`` sends
    FILE_REQUEST packets with ``sendCmd(targetId, packet, false)``
    — the third arg is ``calCrc16``. FILE_REQUEST packets go out
    with bit 7 of the protocol_type byte set and a zeroed payload
    CRC. Mirroring that avoids the M2 firmware silently ignoring
    our packets on the file_stream WS.
    """
    header = bytearray(10)
    header[0:2] = WSV2_FRAME_HEADER
    length = len(payload)
    header[2] = (length >> 16) & 0xFF
    header[3] = (length >> 8) & 0xFF
    header[4] = length & 0xFF
    header[5] = (protocol_type & 0x7F) | (0 if cal_crc16 else 0x80)
    payload_crc = _crc16(payload) if cal_crc16 else 0
    header[6] = (payload_crc >> 8) & 0xFF
    header[7] = payload_crc & 0xFF
    header_crc = _crc16(bytes(header[0:8]))
    header[8] = (header_crc >> 8) & 0xFF
    header[9] = header_crc & 0xFF
    return bytes(header) + payload


def _decode_frames(buffer: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    """Extract complete frames from ``buffer``.

    Returns ``(frames, remainder)`` where each frame is
    ``(protocol_type, payload_bytes)`` and ``remainder`` is the unread
    tail (used by callers that aggregate fragmented WS messages).
    Frames with a bad header or payload CRC are silently skipped — the
    parser advances one byte and re-syncs on the next ``0xBA 0xBE``.
    """
    frames: list[tuple[int, bytes]] = []
    pos = 0
    n = len(buffer)
    while pos + 10 <= n:
        if buffer[pos] != 0xBA or buffer[pos + 1] != 0xBE:
            pos += 1
            continue
        length = (
            (buffer[pos + 2] << 16)
            | (buffer[pos + 3] << 8)
            | buffer[pos + 4]
        )
        total = 10 + length
        if pos + total > n:
            break
        header = buffer[pos:pos + 8]
        header_crc = (buffer[pos + 8] << 8) | buffer[pos + 9]
        if _crc16(header) != header_crc:
            pos += 1
            continue
        crc_disabled = bool(buffer[pos + 5] & 0x80)
        protocol_type = buffer[pos + 5] & 0x7F
        payload = buffer[pos + 10:pos + total]
        if not crc_disabled:
            payload_crc = (buffer[pos + 6] << 8) | buffer[pos + 7]
            if _crc16(payload) != payload_crc:
                pos += 1
                continue
        frames.append((protocol_type, payload))
        pos += total
    return frames, buffer[pos:]

# Focus height, as xTool Studio's manual focus (GS009-CLASS-4 bundle):
# Studio shows the material thickness as the laser-head Z minus 6, takes
# 0-150 mm in steps of 0.1 mm, and moves the head with ``goTo`` to the
# thickness plus 6.
FOCUS_Z_OFFSET = 6.0
FOCUS_MIN = 0.0
FOCUS_MAX = 150.0
PATH_FOCUS_CONTROL = "/v1/laser-head/focus/control"
# Statuses in which Studio refuses a focus move: a job (or framing) is
# under way, the laser is measuring, or it reports an error.
_FOCUS_BUSY = frozenset({
    XtoolStatus.PROCESSING_READY, XtoolStatus.PROCESSING, XtoolStatus.PAUSED,
    XtoolStatus.FRAME_READY, XtoolStatus.FRAMING, XtoolStatus.CANCELLING,
    XtoolStatus.MEASURING, XtoolStatus.FIRMWARE_UPDATE,
    XtoolStatus.WORKING_API, XtoolStatus.WORKING_BUTTON,
})


def round_focus(value: float) -> float:
    """Round to 0.1 mm with halves up, as Studio's ``Math.round``."""
    return math.floor(value * 10 + 0.5) / 10


def focus_thickness_from_z(z: float) -> float:
    """Material thickness Studio shows for a laser-head Z (mm)."""
    return round_focus(z - FOCUS_Z_OFFSET)


# Mapping of V2 work-mode strings to the integration's normalised status enum.
# Sources: xTool Studio bundle ``/work/mode`` push handler + the
# ``/v1/device/runtime-infos`` `curMode.mode` response field.
WSV2_MODE_MAP: dict[str, XtoolStatus] = {
    "P_BOOT":               XtoolStatus.INITIALIZING,
    "P_SLEEP":              XtoolStatus.SLEEPING,
    "P_IDLE":               XtoolStatus.IDLE,
    "P_READY":              XtoolStatus.PROCESSING_READY,
    "P_WORK":               XtoolStatus.IDLE,
    "P_ONLINE_READY_WORK":  XtoolStatus.PROCESSING_READY,
    "P_OFFLINE_READY_WORK": XtoolStatus.PROCESSING_READY,
    "P_WORKING":            XtoolStatus.PROCESSING,
    "P_WORK_DONE":          XtoolStatus.FINISHED,
    "P_FINISH":             XtoolStatus.FINISHED,
    "P_MEASURE":            XtoolStatus.MEASURING,
    # The P3's firmware (40.23.012): waiting for the pairing button (idle,
    # as Studio counts the X1's SecureConfirm), bed levelling, Wi-Fi setup.
    "P_INIT":               XtoolStatus.INITIALIZING,
    "P_SECURE_CONFIRM":     XtoolStatus.IDLE,
    "P_BOTTOM_BED_LEVELING": XtoolStatus.MEASURING,
    "P_WIFI_CONFIG":        XtoolStatus.WIFI_SETUP,
    # Not a job: Studio puts the P3 in it while it stitches photos of the
    # close camera, and shows it as a state of its own.
    "P_WORK_BUSY":          XtoolStatus.BUSY,
    "P_UPGRADE":            XtoolStatus.FIRMWARE_UPDATE,
    "P_ERROR":              XtoolStatus.ERROR_LIMIT,
    "P_EMERGENCY_STOP":     XtoolStatus.ERROR_LIMIT,
}


# The P3 reports ``mode: "Work"`` with the job phase in ``subMode``, as
# Studio's P3 getCurrentStatus reads it (``Work.workReady`` /
# ``Work.working`` / ``Work.workPause``).
_WSV2_WORK_SUB_MODES: dict[str, XtoolStatus] = {
    "WORKREADY": XtoolStatus.PROCESSING_READY,
    "WORKING":   XtoolStatus.PROCESSING,
    "WORKPAUSE": XtoolStatus.PAUSED,
}


def map_wsv2_mode(mode: Any, sub_mode: Any = "") -> XtoolStatus | None:
    """Status for a V2 ``mode`` / ``subMode`` pair."""
    mode_s = str(mode or "").upper()
    if mode_s == "WORK":
        status = _WSV2_WORK_SUB_MODES.get(str(sub_mode or "").upper())
    else:
        status = WSV2_MODE_MAP.get(mode_s)
    if status is None and mode_s:
        _LOGGER.debug("V2 mode %r (subMode %r) not mapped, status unchanged", mode, sub_mode)
    return status


# The P3 sends these pushes under other URLs.
_WSV2_PUSH_URL_ALIASES: dict[str, str] = {
    "/work/mode_change": "/work/mode",
    "/work/status": "/device/status",
}


# Map firmware-emitted button-press strings to the canonical
# ``XtoolEvent`` button event types. The "SHOERT_PRESS" misspelling
# was reported in live MetalFab traces (issue #3) — normalising here
# keeps the entity vocabulary stable regardless of typo or case.
_BUTTON_EVENT_TYPE_MAP: dict[str, str] = {
    "SHORT_PRESS":  "short_press",
    "SHOERT_PRESS": "short_press",  # firmware typo
    "LONG_PRESS":   "long_press",
    "DOUBLE_PRESS": "double_press",
    "DOUBLE_CLICK": "double_press",
}


def _normalise_button_event(raw: object) -> str | None:
    """Normalise ``/button/status BUTTON`` push ``type`` strings."""
    if raw is None:
        return None
    return _BUTTON_EVENT_TYPE_MAP.get(str(raw).upper())


# ``/accessory/status`` push parsers, keyed by the leading M-code
# head. The push payload mirrors the per-accessory ``info_mcode``
# poll reply (minus the M-code prefix), so each parser delegates
# to the existing ``parse_info`` in the matching accessory
# definition. Returned dict drops into the accessory's ``fields``
# in the V2 coordinator's accessory-merge step.
def _parse_accessory_push(head: str, body: str) -> dict[str, Any]:
    """Decode an `/accessory/status` push body for the given M-code.

    ``head`` is the leading M-code (e.g. ``M9064``); ``body`` is
    the trailing token string (everything after the first space in
    the push's ``mcode`` field).
    """
    # Lazy import — accessories package depends on this module's
    # F0F7 helpers, so we can't pull definitions at module load.
    from ..accessories import ACCESSORY_DEFINITIONS
    from ..accessories.base import (
        MCODE_FAN_INFO,
        MCODE_FAN_SET_GEAR,
        MCODE_PURIFIER_INFO,
        MCODE_PURIFIER_SET_GEAR,
    )

    # The push frames carry the *output* of an action, not the
    # info-poll reply, so the wire shape differs per M-code.
    # ``M9064 A<n> B<n> C<n> D<n> S<n>`` is the DuctFanV3 push
    # shape (5 positional tokens, no version anchor). DuctFan V1
    # entities don't read the V3-only fields ``mode_class`` /
    # ``current_gear``, so applying the V3 parser to a V1 push
    # is harmless; if a future V1-IF2 capture shows divergent
    # wire shape we can re-introduce a per-type dispatch here.
    if head == MCODE_FAN_SET_GEAR:
        from ..accessories.duct_fan import parse_fan_v3_push
        try:
            return parse_fan_v3_push(body)
        except Exception:
            return {}
    if head == MCODE_FAN_INFO:
        try:
            return ACCESSORY_DEFINITIONS["DuctFanV3"].parse_info(body)
        except Exception:
            return {}
    if head in (MCODE_PURIFIER_INFO, MCODE_PURIFIER_SET_GEAR):
        try:
            return ACCESSORY_DEFINITIONS["Purifier"].parse_info(body)
        except Exception:
            return {}
    return {}


_LOGGER = logging.getLogger(__name__)


def connection_of_interface(iface: str) -> str | None:
    """The Connection state for one of the laser's interfaces.

    ``wlan*`` is Wi-Fi and ``eth*`` is Ethernet. Other interfaces (the
    USB network link ``usb*``, loopback) are not a way Home Assistant
    reaches a laser, so they give no state.
    """
    if iface.startswith("wlan"):
        return "wifi"
    if iface.startswith("eth"):
        return "ethernet"
    return None


def _ssl_context() -> ssl.SSLContext:
    """SSL context that accepts self-signed device certs.

    Uses HA's ``get_default_no_verify_context()`` helper which is
    cached at module import time and returns an SSLContext with
    ``check_hostname=False`` + ``verify_mode=CERT_NONE`` already set.
    Avoids the three blocking calls
    (``ssl.create_default_context``, ``set_default_verify_paths``,
    ``load_default_certs``) that ``ssl.create_default_context()``
    would otherwise trigger on the event loop.
    """
    return get_default_no_verify_context()


class _PendingRequest:
    """One in-flight request awaiting its response by ``transactionId``."""

    __slots__ = ("future", "deadline")

    def __init__(self, deadline: float) -> None:
        self.future: asyncio.Future[dict[str, Any]] = asyncio.Future()
        self.deadline = deadline


class WSV2RequestError(RuntimeError):
    """Non-zero ``code`` in a V2 response; carries the response ``data``."""

    def __init__(self, method: str, url: str, code: int, msg: str, data: Any) -> None:
        super().__init__(f"V2 {method} {url} returned code {code}: {msg}")
        self.code = code
        self.data = data


class WSV2PairingRequired(ConnectionError):
    """The device wants a button press before it accepts this client."""


class WSV2PairingFailed(ConnectionError):
    """Pairing ended without a token — ``reason`` is ``timeout`` or ``blocked``."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"V2 pairing failed: {reason}")
        self.reason = reason


class LiveVideoBusy(RuntimeError):
    """This camera is live already: the laser streams it once."""


@dataclass
class _LiveSession:
    """The camera that is live, until another one takes over."""

    camera: str
    done: asyncio.Event = field(default_factory=asyncio.Event)
    ws: Any = None
    taken_over: bool = False


class _ParityFailed(Exception):
    """Internal wrapper: parity failed after the socket opened."""

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


_SECRET_KEYS = frozenset({"token", "sessionToken"})


def _is_auth_rejection(code: Any, msg: Any) -> bool:
    """Whether a reply says this client is not, or no longer, authorized.

    Seen on the O1 (40.101.014.01.ht11): 401 / 403, or ``code -2`` with
    ``need user auth`` for a request without a valid session.
    """
    return code in (401, 403) or (code == -2 and "need user auth" in str(msg).lower())


def _redact(value: Any) -> Any:
    """Mask pairing secrets before a payload reaches the debug log."""
    if isinstance(value, dict):
        return {
            k: ("***" if k in _SECRET_KEYS and v else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _local_timezone() -> str:
    """Best-effort IANA timezone string for the parity handshake."""
    try:
        tz = datetime.now().astimezone().tzinfo
        return str(tz) if tz is not None else ""
    except Exception:
        return ""


# The persistent settings the config read asks for (``/v1/device/configs``
# with a ``kv`` key list); the same keys ``_apply_configs`` and the
# DEVICE_CONFIG push latch
CONFIG_READ_KEYS: tuple[str, ...] = (
    "flameAlarm", "beepEnable", "gapCheck", "machineLockCheck", "autoSleepEnable",
    "fillLightBrightFront", "fillLightBrightBack", "purifierTimeout", "workingMode",
    "airAssistDelay", "airassistCut", "airassistGrave", "sleepTimeout",
    "sleepTimeoutOpenGap", "printToolType", "mdMode",
)


# Studio's ``uvReady``.
PATH_UV_LASER = "/v1/device/uv-laser"
# The UV laser ready read is tried this many times after a connect
# before it waits for the slow cadence (it can time out at boot).
UV_READY_TRIES = 3
# Tries for the F2 Ultra UV laser information and interface reads after
# a connect; a laser that is still booting may not answer them yet.
LASER_INFO_TRIES = 3
# Studio waits up to 2 minutes for autofocus; Focusing ends after this
# even if the finish push was missed.
FOCUSING_TIMEOUT = 150.0
# Statuses only the Status details produce.
_STATUS_OVERLAYS = frozenset({
    XtoolStatus.FOCUSING, XtoolStatus.WARMING_UP,
    XtoolStatus.LASER_OVERHEAT,
})
# Base statuses the details may replace (no job, no error).
_STATUS_QUIET = frozenset({
    XtoolStatus.IDLE, XtoolStatus.SLEEPING, XtoolStatus.FINISHED,
    XtoolStatus.INITIALIZING, XtoolStatus.PROCESSING_READY,
    XtoolStatus.UNKNOWN,
})


def calibration_value(value: Any) -> Any:
    """Return a stored calibration value in a readable form.

    Offsets are stored as G-code, such as ``M531X-0.26Y0.01P`` (an XY
    offset in mm) or ``M533S0.0B`` (an angle); others are numbers.
    """
    if isinstance(value, str):
        xy = re.fullmatch(r"M531X(-?[0-9.]+)Y(-?[0-9.]+)[A-Z]?", value.strip())
        if xy:
            return {"x": float(xy.group(1)), "y": float(xy.group(2))}
        angle = re.fullmatch(r"M533S(-?[0-9.]+)[A-Z]?", value.strip())
        if angle:
            return float(angle.group(1))
    return value


def calibration_time(blob: str) -> datetime | None:
    """Return the camera calibration time (``calib_time``) of the grid.

    The laser stores it as local time without a zone; Home Assistant's
    time zone is assumed.
    """
    from homeassistant.util import dt as dt_util

    try:
        text = json.loads(blob).get("calib_time")
    except (ValueError, AttributeError):
        return None
    parsed = dt_util.parse_datetime(str(text)) if text else None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return parsed


class WSV2Protocol(XtoolProtocol):
    """V2 protocol — TLS WS request/response + push events.

    Owns the ``function=instruction`` connection and a lazy
    ``function=file_stream`` connection used during firmware/G-code
    uploads. Push events update ``self._latest`` in place; explicit
    queries (``poll_state``) issue a `GET` request and update ``state``
    from the JSON reply.
    """

    # Push-cached fields that overrule the poll snapshot when a push
    # has more recent data. Used by both ``poll_state`` (drain at end
    # of cycle) and the push-notify callback (drain + emit immediately
    # so entity state surfaces in HA without waiting for next poll).
    _LATEST_STATE_FIELDS: tuple[str, ...] = (
        "status", "task_id", "task_time", "cover_open", "machine_lock",
        "last_job_time_seconds", "focus_thickness", "engraving_lens",
        "wifi_signal", "wifi_ssid", "wifi_channel", "connection", "flame_alarm_record",
        "cooling_fan_running", "smoking_fan_running", "smoking_fan_installed",
        "uv_fire_alarm",
        "water_pump_running", "water_line_ok", "water_temperature",
        "water_flow", "cpu_temp", "ambient_temp", "ambient_humidity",
        "heating_status", "film_buffer_ready", "film_position_ready",
        "powder_loop_running", "ink_cyan", "ink_black", "ink_magenta",
        "ink_white", "ink_yellow", "clean_water", "waste_water",
        "heater_connected", "drawer_open", "cpu_fan_running",
        "gyro_x", "gyro_y", "gyro_z",
        "position_x", "position_y", "position_z",
        "last_distance_mm", "display_brightness",
        "fill_light_a", "fill_light_b",
        "flame_alarm_v2_enabled", "beep_enabled_v2",
        "gap_check_enabled", "machine_lock_check_enabled",
        "purifier_timeout", "working_mode",
        "stops_when_moved", "auto_sleep_enable",
        "air_assist_close_delay", "smoking_fan_duration",
        "air_assist_gear_cut", "air_assist_gear_grave",
        "sleep_timeout", "sleep_timeout_open_gap",
        "fill_light_auto_off", "ir_light_auto_off",
        "print_tool_type", "flame_level_hl", "md_mode_enabled",
        "working_seconds", "session_count", "standby_seconds",
        "tool_runtime_seconds", "alarm_present",
    )

    # URL routing keys carried in the V2 instruction-frame ``url:`` field.
    # Exposed as class attributes so per-model subclasses (P2S, DT001, M2…)
    # can override them without copying the whole ``poll_state`` body. The
    # values below are the F1/F2-family norm — verified against Studio
    # v1.7.23 per-model extension bundles in ``exts.zip``.
    PATH_DEVICE_INFO = "/v1/device/machineInfo"
    PATH_RUNTIME_INFOS = "/v1/device/runtime-infos"
    PATH_CONFIGS_GET = "/v1/device/configs"
    PATH_CONFIGS_SET = "/v1/device/configs"
    PATH_STATISTICS = "/v1/device/statistics"
    PATH_PROGRESS = "/v1/processing/progress"
    PATH_ALARMS = "/v1/device/alarms"
    PATH_PROCESSING_STATE = "/v1/processing/state"
    PATH_CAMERA_SNAP = "/v1/camera/snap"
    PATH_UPGRADE_MODE = "/v1/device/upgrade-mode"

    # The config keys the firmware has, where Studio's extension lists
    # them; the shared setting switches of other keys are left out.
    # None: not listed, every shared switch is made.
    SETTINGS: frozenset[str] | None = None

    def _apply_latest_to_state(self, state: XtoolDeviceState) -> None:
        """Drain push-cached ``self._latest`` values into ``state``.

        Called from both ``poll_state`` (end-of-cycle merge) and the
        push-notify callback wired by the coordinator (immediate
        propagation when a DEVICE_CONFIG / peripheral push arrives).
        """
        for k in self._LATEST_STATE_FIELDS:
            if k in self._latest:
                setattr(state, k, self._latest[k])
        base = self._latest.get("status", state.status)
        if base in _STATUS_OVERLAYS:
            base = XtoolStatus.UNKNOWN
        state.status = self._effective_status(base)

    def _effective_status(self, base: Any) -> Any:
        """Return Status with the details Studio shows beside the mode.

        The laser's work mode stays the base. Laser overheat wins over
        everything; a job or an error wins over the rest. Otherwise
        autofocus shows as Focusing, and a UV laser that is not ready
        yet as Warming up.
        """
        if self._laser_overheat:
            return XtoolStatus.LASER_OVERHEAT
        if base not in _STATUS_QUIET:
            return base
        if (
            self._focusing_since is not None
            and time.monotonic() - self._focusing_since < FOCUSING_TIMEOUT
        ):
            return XtoolStatus.FOCUSING
        if self._uv_ready is False and base == XtoolStatus.IDLE:
            return XtoolStatus.WARMING_UP
        return base

    async def _poll_status_reads(self) -> None:
        """Read whether the UV laser is ready, as Studio's ``uvReady``.

        Pushes keep it current after that. After a connect it is read on
        each poll until it answers, up to ``UV_READY_TRIES`` times; the
        laser can be too busy to answer while it boots.
        """
        self._status_read_tries += 1
        try:
            r = await self.request(PATH_UV_LASER, "GET", timeout=8.0)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 %s failed: %s", PATH_UV_LASER, err)
        else:
            if isinstance(r, dict) and r.get("uv_ready") is not None:
                self._uv_ready = str(r["uv_ready"]) == "1"
                self._status_reads_known = True
        if self._status_read_tries >= UV_READY_TRIES:
            self._status_reads_known = True

    def _note_status_push(self, module: Any, typ: Any) -> None:
        """Track the Status details from pushes, as Studio does."""
        if module == "STATUS_CONTROLLER":
            if typ == "FOCUS_STARTED":
                self._focusing_since = time.monotonic()
            elif typ in ("FOCUS_FINISHED", "FOCUS_STOPED", "FOCUS_STOPPED"):
                self._focusing_since = None
        elif module == "LASER_HEAD":
            if typ == "UV_PREPARE":
                self._uv_ready = False
            elif typ == "UV_READY":
                self._uv_ready = True
            elif typ == "TMP_HIGH":
                self._laser_overheat = True
            elif typ == "TMP_RECOVER":
                self._laser_overheat = False

    def __init__(self, host: str, port: int = WSV2_PORT) -> None:
        super().__init__(host)
        self._port = port
        self._session: aiohttp.ClientSession | None = None
        self._ws_instr: aiohttp.ClientWebSocketResponse | None = None
        self._ws_file: aiohttp.ClientWebSocketResponse | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._pending: dict[int, _PendingRequest] = {}
        self._heartbeat_pending: asyncio.Future[dict[str, Any]] | None = None
        # True once /v1/device/statistics has given a working time;
        # until then machineInfo's ``worktime`` is used.
        self._statistics_has_time = False
        self._transaction_counter = 0
        # Single-byte channel counter for the file-transfer sliding-window
        # protocol (Studio ``Rv.MAX_CHANNEL = 255``). Each concurrent
        # download picks a distinct channel; the wraparound is fine —
        # channels only clash if 256+ downloads race simultaneously.
        self._file_channel_counter = 0
        # The camera whose live video runs, if one does
        self._live: _LiveSession | None = None
        self._latest: dict[str, Any] = {}
        self._connected = False
        self._connect_lock = asyncio.Lock()
        # Permanent pairing token (persisted by the caller) and the
        # per-connection session token parity hands out alongside it.
        # ``on_pairing_token`` fires when the device issues a new token.
        self.pairing_token = ""
        self.on_pairing_token: Callable[[str], None] | None = None
        self._session_token = ""
        # Cleared when a firmware only completes parity without the
        # ``token`` field; kept for the life of this protocol instance.
        self._parity_with_token = True
        # Set by ``pair()``: a 406 then waits for the button press until
        # this monotonic deadline instead of failing.
        self._pairing_deadline: float | None = None
        # Until when another client pairs with the device (monotonic)
        self._other_pairing_until = 0.0
        # Set when a request on an open connection was refused as not
        # authorized; the coordinator then starts the reauth flow.
        self._auth_rejected = False
        # Coordinator stamps the resolved XtoolDeviceModel via set_model();
        # poll_state reads it to gate per-model peripheral queries.
        self._model: Any = None
        # Slow-cadence counter for /v1/device/statistics + /v1/device/configs
        # — re-querying every poll wastes bandwidth + device CPU.
        self._poll_counter = 0
        # Raw work mode (``P_IDLE``, ``P_AUTOFOCUS`` …) from the last
        # poll or push.
        self._device_mode = ""
        # True once the focus height was read on this connection.
        self._focus_known = False
        # Per-connection cache of peripheral types the firmware refused
        # (`code -3`, `code -2`, `code 10`, `code 1`). Avoids re-hammering
        # endpoints the model doesn't expose. Cleared on every fresh
        # connect so a firmware upgrade re-probes.
        self._unsupported_peripheral_types: set[str] = set()
        # Per-connection cache of /v1/device/configs keys whose firmware
        # validator demands JSON ``true``/``false`` instead of int 0/1.
        # HJ003 / GS003 firmware rejects bool with ``code 1: failed`` so
        # set_config defaults to int (issue #3, v2.3.3); F2 Ultra UV
        # firmware (40.130.021.00.ht2) rejects the int with
        # ``[type_error.302] type must be boolean, but is number`` —
        # set_config detects that error string, caches the key here and
        # retries with the bool. Cleared on reconnect so a firmware
        # upgrade re-probes.
        self._config_keys_bool: set[str] = set()
        # Per-connection cache of top-level endpoints the firmware
        # rejected (``code -2 / -3 / 10 / 1 / 404``). Mirrors the
        # ``_unsupported_peripheral_types`` pattern but for the slow-
        # cadence poll endpoints (`/v1/device/alarms`,
        # `/v1/device/statistics`) that several V2 models don't
        # expose — F1 / GS005 / HJ003 / M1Ultra / P3 / P2S / DT001 all
        # lack `/v1/device/alarms`; GS006 / P2S / DT001 lack
        # `/v1/device/statistics`. Cached endpoints get skipped on
        # subsequent polls to suppress log noise.
        self._unsupported_endpoints: set[str] = set()
        self._config_read_body: dict[str, Any] | None = None
        self._config_read_known = False
        # Status details Studio tracks beside the work mode (F2 Ultra
        # UV): the UV laser is ready (None until read), it is too hot,
        # and autofocus started (monotonic time).
        self._uv_ready: bool | None = None
        self._laser_overheat = False
        self._focusing_since: float | None = None
        self._status_reads_known = False
        self._status_read_tries = 0
        # Engraving lens, Wi-Fi signal and what Studio calibrated
        # (F2 Ultra UV), read again on each connection.
        self._laser_info_known = False
        self._laser_info_tries = 0
        # Which interface Home Assistant reaches the laser on, read
        # once per connection, first thing in the poll.
        self._connection_known = False
        self._connection_tries = 0
        self.calibration_time: datetime | None = None
        self.calibration_info: dict[str, Any] = {}
        # The red dot is on whenever the laser powers on, and the
        # firmware does not report it on every model, so it is assumed
        # on for each new connection unless the laser reports it.
        self._assume_red_dot_on = False
        self._red_dot_reported = False
        self._assume_smoking_fan_off = False
        # One photo per camera waiting or being taken, and one file
        # transfer at a time (see camera_snap).
        self._camera_pending: dict[str, asyncio.Future[bytes | None]] = {}
        self._camera_lock = asyncio.Lock()
        # Push-event queue drained by the coordinator each poll. Each
        # entry is ``(kind, event_type, attrs)``. Push handlers in
        # ``_dispatch_push`` append; the WS-V2 coordinator forwards
        # everything to HA's dispatcher under the event-loop thread.
        self._pending_events: list[tuple[str, str, dict[str, Any] | None]] = []
        # Track the most recently push-emitted job event so the
        # coordinator's poll-cycle transition detector doesn't
        # re-fire the same event when the next poll arrives. Tuple
        # is ``(task_id_or_empty, event_kind)``.
        self._last_push_job_event: tuple[str, str] | None = None
        # `/accessory/status` push lands here as
        # ``(mcode_head, {field: value, …})`` tuples — the WS-V2
        # coordinator drains the list in ``_poll_accessories`` and
        # merges parsed values into the matching paired-accessory
        # state so the entity layer refreshes between BT polls.
        self._pending_accessory_updates: list[tuple[str, dict[str, Any]]] = []
        # Coordinator sets this callback during connect; it fires after
        # every ``_dispatch_push`` so entity state surfaces in HA
        # without waiting for the next 5s poll cycle. ``None`` until
        # the coordinator wires it (or for code paths that don't need
        # immediate UI feedback).
        self._push_notify: Callable[[], None] | None = None
        # Aggregator for partial BINARY frames — V2 firmware sometimes
        # splits a single CRC-wrapped envelope across multiple WS
        # messages, so we always feed bytes through ``_decode_frames``
        # which yields whole envelopes only.
        self._rx_buffer = bytearray()

    def _next_transaction_id(self) -> int:
        """Mirror Studio's ``generateTransactionId`` — wrap below the
        reserved ping id so the two pools never collide."""
        self._transaction_counter += 1
        if self._transaction_counter > WSV2_TRANSACTION_ID_WRAP:
            self._transaction_counter = 1
        return self._transaction_counter

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def file_transfer_running(self) -> bool:
        """True while a file goes to the laser on this session's file socket.

        Closing the connection would end it, so the coordinator keeps
        the connection when a poll fails meanwhile.
        """
        return False

    # ── live video ────────────────────────────────────────────────────

    @property
    def live_camera(self) -> str | None:
        """The camera that is live now, by its live name."""
        return self._live.camera if self._live is not None else None

    async def live_video(self, camera_name: str) -> AsyncIterator[bytes]:
        """The camera's live H.264 (Annex B), as Studio's live monitor gets it.

        ``POST /v1/platform/camera/live`` ``{name, action: start}``, then
        the frames of the ``media_stream`` socket (same session id), each
        one stream byte and an access unit; ``action: stop`` when the
        caller closes the iterator. One camera at a time: the laser
        takes one media socket per client. As in Studio's live monitor,
        a camera that asks while another is live takes over: the other's
        video stops and ends with :class:`LiveVideoTakenOver`. Raises
        :class:`LiveVideoBusy` for the camera that is live already.
        """
        current = self._live
        if current is not None:
            if current.camera == camera_name:
                raise LiveVideoBusy(camera_name)
            current.taken_over = True
            if current.ws is not None:
                await current.ws.close()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(LIVE_TAKEOVER_SECONDS):
                    await current.done.wait()
        if not self._connected or self._session is None:
            await self.connect()
        session = self._live = _LiveSession(camera_name)
        url = (
            f"wss://{self.host}:{self._port}{WSV2_PATH}"
            f"?id={_CLIENT_SESSION_ID}&function=media_stream"
        )
        try:
            async with self._session.ws_connect(
                url, ssl=_ssl_context(), heartbeat=None, max_msg_size=0,
            ) as ws:
                session.ws = ws
                await self.request(
                    WSV2_PATH_CAMERA_LIVE, "POST", params={"name": camera_name, "action": "start"},
                )
                heartbeat = asyncio.create_task(
                    self._media_heartbeat(ws), name=f"xTool media heartbeat {camera_name}",
                )
                try:
                    buffer = b""
                    async for message in ws:
                        if message.type != aiohttp.WSMsgType.BINARY:
                            break
                        frames, buffer = _decode_frames(buffer + message.data)
                        for frame_type, payload in frames:
                            if frame_type == WSV2_PROTOCOL_MEDIA_STREAM and len(payload) > 1:
                                yield payload[1:]
                    if session.taken_over:
                        raise LiveVideoTakenOver(camera_name)
                finally:
                    heartbeat.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await heartbeat
                    with contextlib.suppress(Exception):
                        await self.request(
                            WSV2_PATH_CAMERA_LIVE, "POST",
                            params={"name": camera_name, "action": "stop"},
                        )
        finally:
            if self._live is session:
                self._live = None
            session.done.set()

    # ── connection lifecycle ──────────────────────────────────────────

    async def connect(self) -> None:
        async with self._connect_lock:
            if self._connected and self._ws_instr and not self._ws_instr.closed:
                return
            await self._open_instruction_ws()

    async def pair(self, timeout: float) -> None:
        """Connect, waiting up to ``timeout`` s for a button press on 406.

        Leaves the connection open on success; ``pairing_token`` then
        holds the token the device issued (empty when it needs none).
        """
        self._pairing_deadline = time.monotonic() + timeout
        try:
            await self.connect()
        finally:
            self._pairing_deadline = None

    async def _open_instruction_ws(self) -> None:
        try:
            await self._open_and_handshake(self._parity_with_token)
            return
        except _ParityFailed as failure:
            err = failure.error
            self._raise_if_pairing_error(err)
            # Older firmware might reject the token field Studio 1.10
            # added; retry once without it before giving up.
            if not self._parity_with_token or self.pairing_token:
                raise ConnectionError(f"V2 parity handshake failed: {err}") from err
        _LOGGER.info(
            "V2 parity with token field failed for %s (%s) — retrying without it",
            self.host, err,
        )
        try:
            await self._open_and_handshake(False)
        except _ParityFailed as failure:
            self._raise_if_pairing_error(failure.error)
            raise ConnectionError(
                f"V2 parity handshake failed: {failure.error}"
            ) from failure.error
        self._parity_with_token = False

    @staticmethod
    def _raise_if_pairing_error(err: BaseException) -> None:
        if isinstance(err, (WSV2PairingFailed, WSV2PairingRequired)):
            raise err
        code = getattr(err, "code", None)
        if code == WSV2_PAIRING_REQUIRED:
            raise WSV2PairingRequired(str(err)) from err
        if code in WSV2_PAIRING_BLOCKED:
            raise WSV2PairingFailed("blocked") from err

    async def _open_and_handshake(self, include_token: bool) -> None:
        url = (
            f"wss://{self.host}:{self._port}{WSV2_PATH}"
            f"?id={_CLIENT_SESSION_ID}&function=instruction"
        )
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        _LOGGER.debug("V2 connecting to %s", url)
        try:
            self._ws_instr = await self._session.ws_connect(
                url,
                ssl=_ssl_context(),
                timeout=aiohttp.ClientTimeout(total=15),
                # RFC 6455 PING/PONG every 20 s — mirrors Chromium's
                # implicit WebSocket keepalive. Surfaces dead sockets
                # faster than waiting for our app-level pong-timeout.
                heartbeat=20.0,
                max_msg_size=0,
                # Origin Studio's renderer sends. Custom scheme
                # ``atomm:`` is registered as privileged + secure +
                # corsEnabled (see Electron main.js
                # ``protocol.registerSchemesAsPrivileged``); the
                # renderer page lives at ``atomm://renderer/...`` so the
                # shared worker's WebSocket handshake reports this Origin.
                headers={"Origin": "atomm://renderer"},
                # ``compress`` left at aiohttp default (15) so we offer
                # ``permessage-deflate; client_max_window_bits=15`` —
                # closest match to Chromium's valueless offer per
                # RFC 7692 §4.
            )
        except Exception as err:
            _LOGGER.debug("V2 connect failed for %s: %s", self.host, err)
            await self._close_quiet()
            raise ConnectionError(f"V2 WebSocket connect failed: {err}") from err
        _LOGGER.debug("V2 WS open to %s — sending parity handshake", self.host)
        # Reset the per-connection peripheral-rejection cache — fresh
        # firmware revisions might expose types the previous one didn't.
        self._unsupported_peripheral_types.clear()
        self._unsupported_endpoints.clear()
        # The firmware never reports whether the exhaust fan runs, so
        # it is assumed off on each new connection (after the laser
        # powers on, or after HA or the network reconnects) and then
        # follows HA's own commands. Drop any value from the last
        # connection so it cannot overrule that.
        self._latest.pop("smoking_fan_running", None)
        self._assume_smoking_fan_off = True
        self._config_keys_bool.clear()
        # The config read body that works is found again for each connection
        self._config_read_body = None
        self._config_read_known = False
        # Read again for each connection: after a power cut the UV
        # laser is cold, and a value from before the cut is stale.
        self._uv_ready = None
        self._laser_overheat = False
        self._focusing_since = None
        self._status_reads_known = False
        self._status_read_tries = 0
        self._laser_info_known = False
        self._laser_info_tries = 0
        self._connection_known = False
        self._connection_tries = 0
        self._assume_red_dot_on = True
        self._red_dot_reported = False
        # Read the focus height again on the next poll.
        self._focus_known = False
        self._session_token = ""
        self._auth_rejected = False
        self._reader_task = asyncio.create_task(self._reader_loop())
        # Parity handshake must complete before any user request fires
        # — V2 firmware closes the WS otherwise.
        try:
            await self._send_first_message(include_token)
        except Exception as err:
            _LOGGER.info(
                "V2 parity handshake failed for %s: %s", self.host, err,
            )
            await self._close_quiet()
            raise _ParityFailed(err) from err
        if self._ws_instr is None or self._ws_instr.closed:
            await self._close_quiet()
            raise _ParityFailed(ConnectionError("V2 WebSocket closed during the handshake"))
        # Only now: no request may go out before the handshake succeeded
        self._connected = True
        _LOGGER.debug("V2 parity handshake OK — starting heartbeat")
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def disconnect(self) -> None:
        self._other_pairing_until = 0.0
        await self._close_quiet()

    # --- Another client pairing ---------------------------------------------

    def _note_mode(self, mode: Any) -> None:
        """Follow the device's mode: another client pairs while it is SecureConfirm."""
        mode = str(mode or "").upper()
        if self._pairing_deadline is not None or not mode:
            # It waits for the button to pair this client, or a push
            # carried no mode
            return
        if mode in WSV2_SECURE_CONFIRM_MODES:
            self._other_pairing_until = time.monotonic() + WSV2_SECURE_CONFIRM_SECONDS
        else:
            self._other_pairing_until = 0.0

    @property
    def other_client_pairing(self) -> bool:
        """The device waits for its button to pair another client."""
        return time.monotonic() < self._other_pairing_until

    async def _wait_while_another_client_pairs(self) -> None:
        while self.other_client_pairing:
            await asyncio.sleep(min(0.5, max(0.01, self._other_pairing_until - time.monotonic())))

    async def _close_quiet(self) -> None:
        # Take the connection over before the first await: a connect
        # that runs meanwhile (a poll while a heartbeat timeout closes
        # the old connection) opens its own, which must not be dropped
        # here (its session would never be closed).
        self._connected = False
        self._session_token = ""
        tasks = (self._reader_task, self._heartbeat_task)
        sockets = (self._ws_instr, self._ws_file)
        session = self._session
        pending = self._pending
        heartbeat_pending = self._heartbeat_pending
        self._reader_task = None
        self._heartbeat_task = None
        self._ws_instr = None
        self._ws_file = None
        self._session = None
        self._pending = {}
        self._heartbeat_pending = None
        self._transaction_counter = 0
        self._rx_buffer = bytearray()
        # Resolve any outstanding requests so callers don't hang.
        for request in pending.values():
            if not request.future.done():
                request.future.set_exception(
                    ConnectionError("V2 WebSocket closed")
                )
        if heartbeat_pending is not None and not heartbeat_pending.done():
            heartbeat_pending.set_exception(
                ConnectionError("V2 WebSocket closed")
            )
        for t in tasks:
            if t and not t.done() and t is not asyncio.current_task():
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
        for ws in sockets:
            if ws and not ws.closed:
                try:
                    await ws.close()
                except Exception:
                    pass
        if session and not session.closed:
            try:
                await session.close()
            except Exception:
                pass

    # ── request/response API ──────────────────────────────────────────

    async def request(
        self,
        url: str,
        method: str = "GET",
        params: dict | None = None,
        data: dict | None = None,
        timeout: float = WSV2_REQUEST_TIMEOUT,
        _skip_connect: bool = False,
    ) -> dict[str, Any]:
        """Send a JSON request frame, await the matching response.

        Returns the parsed ``data`` field from the response. Raises
        ``ConnectionError`` on disconnect, ``asyncio.TimeoutError`` on
        timeout, ``RuntimeError`` on non-zero ``code``.

        ``_skip_connect`` is used internally by ``_send_first_message``
        which runs as part of the connect flow itself.
        """
        if not _skip_connect:
            await self._wait_while_another_client_pairs()
        if not _skip_connect and (not self._connected or self._ws_instr is None):
            await self.connect()
        if self._ws_instr is None:
            raise ConnectionError("V2 WebSocket not connected")
        transaction_id = self._next_transaction_id()
        payload: dict[str, Any] = {
            "type": "request",
            "method": method.upper(),
            "url": url,
            "params": params if params is not None else {},
            "data": data if data is not None else {},
            "timestamp": int(time.time() * 1000),
            "transactionId": transaction_id,
        }
        if self._session_token:
            payload["sessionToken"] = self._session_token
        deadline = time.monotonic() + timeout
        pending = _PendingRequest(deadline)
        self._pending[transaction_id] = pending
        frame = _encode_frame(_json_compact(payload).encode("utf-8"))
        _LOGGER.debug(
            "V2 TX %s %s txn=%d params=%s data=%s",
            method, url, transaction_id, _redact(params), _redact(data),
        )
        try:
            await self._ws_instr.send_bytes(frame)
        except Exception as err:
            self._pending.pop(transaction_id, None)
            raise ConnectionError(f"V2 send failed: {err}") from err
        try:
            response = await asyncio.wait_for(pending.future, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(transaction_id, None)
            raise
        code = response.get("code", 0) if isinstance(response, dict) else 0
        if code != 0:
            msg = response.get("msg") or response.get("message") or "unknown"
            err_data = response.get("data") if isinstance(response, dict) else None
            _LOGGER.debug(
                "V2 RX %s %s txn=%d code=%d msg=%s data=%r",
                method, url, transaction_id, code, msg, _redact(err_data),
            )
            if not _skip_connect and _is_auth_rejection(code, msg):
                self._auth_rejected = True
                raise WSV2PairingRequired(f"V2 {method.upper()} {url}: {msg}")
            raise WSV2RequestError(method.upper(), url, code, msg, err_data)
        result = (
            response.get("data") if isinstance(response, dict) else {}
        ) or {}
        _LOGGER.debug(
            "V2 RX %s %s txn=%d data=%r",
            method, url, transaction_id, _redact(result),
        )
        return result

    async def _send_first_message(self, include_token: bool) -> None:
        """Studio's parity handshake — must succeed before any other
        request fires, otherwise V2 firmware tears down the WS.

        Studio 1.10 always sends ``token`` (empty until the device has
        issued one). A 406 means the device wants a button press; only
        ``pair()`` waits for it, a plain connect raises.
        """
        data: dict[str, Any] = {
            "userID": WSV2_USER_UUID,
            "userKey": WSV2_FIRST_MESSAGE_USER_KEY,
            "timezone": _local_timezone(),
        }
        if include_token:
            data["token"] = self.pairing_token
        try:
            result = await self.request(
                "/v1/user/parity",
                "GET",
                data=data,
                timeout=WSV2_FIRST_MESSAGE_TIMEOUT,
                _skip_connect=True,
            )
        except WSV2RequestError as err:
            if err.code != WSV2_PAIRING_REQUIRED or self._pairing_deadline is None:
                raise
            _LOGGER.info("V2 %s asks for a button press to pair", self.host)
            result = await self._await_button_confirm()
        auth_state = result.get("authState") if isinstance(result, dict) else None
        if auth_state == "WAITING_BUTTON_CONFIRM" and self._pairing_deadline is not None:
            _LOGGER.info("V2 %s asks for a button press to pair", self.host)
            result = await self._await_button_confirm()
        elif auth_state in ("DENIED", "WAITING_BUTTON_CONFIRM"):
            raise WSV2PairingRequired(f"V2 parity: {auth_state}")
        self._apply_pairing_result(result)

    def raise_if_auth_rejected(self) -> None:
        """Raise when a request since the last check was refused as not authorized."""
        if self._auth_rejected:
            self._auth_rejected = False
            raise WSV2PairingRequired("the device no longer accepts this client")

    async def _await_button_confirm(self) -> dict[str, Any]:
        """Poll auth-status once per second until the device pairs or gives up."""
        assert self._pairing_deadline is not None
        while time.monotonic() < self._pairing_deadline:
            await asyncio.sleep(1)
            if self._ws_instr is None or self._ws_instr.closed:
                raise ConnectionError(
                    "V2 WebSocket closed while waiting for the button press"
                )
            try:
                return await self.request(
                    WSV2_PATH_AUTH_STATUS,
                    "GET",
                    timeout=WSV2_AUTH_STATUS_TIMEOUT,
                    _skip_connect=True,
                )
            except WSV2RequestError as err:
                if err.code == WSV2_PAIRING_TIMED_OUT:
                    raise WSV2PairingFailed("timeout") from err
                if err.code in WSV2_PAIRING_BLOCKED:
                    raise WSV2PairingFailed("blocked") from err
            except asyncio.TimeoutError as err:
                raise WSV2PairingFailed("timeout") from err
        raise WSV2PairingFailed("timeout")

    def _apply_pairing_result(self, result: dict[str, Any]) -> None:
        self._session_token = str(result.get("sessionToken") or "")
        token = str(result.get("token") or "")
        if token and token != self.pairing_token:
            _LOGGER.info("V2 %s issued a new pairing token", self.host)
            self.pairing_token = token
            if self.on_pairing_token is not None:
                self.on_pairing_token(token)

    # ── action helpers (entity write-paths) ──────────────────────────

    async def set_config(self, key: str, value: Any) -> dict[str, Any]:
        """PUT a single key into ``/v1/device/configs``.

        Studio's bundle uses ``{alias:"config", type:"user",
        kv:{<key>:<value>}}`` for runtime configuration; the same
        envelope is consumed by the V2 firmware's ``configs`` handler.

        Bool / int divergence: V2 firmware schemas split per family:

        * HJ003 (MetalFab) + GS003 (F1 Ultra V2) reject JSON
          ``true``/``false`` for boolean-ish keys with ``code 1:
          failed`` — issue #3 (v2.3.3) coerced bool → int 0/1 to fix.
        * F2 Ultra UV firmware ``40.130.021.00.ht2`` typed those keys
          strictly as boolean and rejects the int with
          ``[type_error.302] type must be boolean, but is number``.

        Strategy: default to int 0/1 (preserves the v2.3.3 fix). On the
        F2UV-specific type-error response, cache the key in
        ``_config_keys_bool`` and retry with the bool. Subsequent
        writes to a cached key skip the int attempt.

        Once the laser takes the value, it is kept as the laser's own
        (``_apply_configs``): the settings are read only every sixth
        poll, and a push may not follow.
        """
        result = await self._put_config(key, value)
        self._apply_configs({"kv": {key: value}})
        return result

    async def _put_config(self, key: str, value: Any) -> dict[str, Any]:
        """PUT the key, as an int first or as a bool (see :meth:`set_config`)."""
        coerced: Any = value
        if isinstance(value, bool) and key not in self._config_keys_bool:
            coerced = 1 if value else 0
        elif (
            isinstance(value, int)
            and not isinstance(value, bool)
            and key in self._config_keys_bool
        ):
            # Key cached as bool on this connection — coerce int back to bool.
            coerced = bool(value)
        try:
            return await self.request(
                self.PATH_CONFIGS_SET,
                "PUT",
                data={"alias": "config", "type": "user",
                      "kv": {key: coerced}},
            )
        except RuntimeError as err:
            err_str = str(err)
            # F2UV firmware ``40.130.021.00.ht2`` raises this error string
            # when an int is passed for a key the firmware schema types as
            # bool. Retry once as bool, regardless of whether the caller
            # passed a bool or an int.
            type_error = "type must be boolean" in err_str
            if (
                type_error
                and key not in self._config_keys_bool
                and isinstance(value, (bool, int))
            ):
                _LOGGER.debug(
                    "V2 set_config key=%s typed boolean by firmware "
                    "— retrying with bool, caching for this connection",
                    key,
                )
                self._config_keys_bool.add(key)
                return await self.request(
                    self.PATH_CONFIGS_SET,
                    "PUT",
                    data={"alias": "config", "type": "user",
                          "kv": {key: bool(value)}},
                )
            raise

    async def set_peripheral(
        self,
        peripheral_type: str,
        action: str | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """PUT a peripheral-control command.

        Studio's V2 bundles route every peripheral write through
        ``PUT /v1/peripheral/param?type=<peripheral>`` with body
        ``{action: "<verb>", ...extra}`` — the same envelope used by
        the GET state-query path. There is no ``/v1/peripheral/control``
        route in any V2 firmware (F1 / GS003-009 / HJ003 / M1Ultra /
        F2UV bundles all confirm), and F2 Ultra UV firmware
        ``40.130.021.00.ht2`` returns ``code 404: Not Found`` for
        anything addressed there.

        Action verb is peripheral-specific (``"on"``/``"off"`` for
        binary peripherals, ``"set_brightness"`` / ``"home"`` /
        ``"measure"`` for richer ones).
        """
        body: dict[str, Any] = {}
        if action is not None:
            body["action"] = action
        if extra:
            body.update(extra)
        return await self.request(
            "/v1/peripheral/param",
            "PUT",
            params={"type": peripheral_type},
            data=body,
        )

    async def sync_blade(self) -> None:
        """Turn the multi-function carriage so it identifies its blade.

        Until then ``knife_head`` reports ``driving: 0``.
        """
        await self.set_peripheral("knife_head", action="get_sync")

    async def set_processing_state(self, action: str) -> dict[str, Any]:
        """PUT ``/v1/processing/state?action=<pause|start|stop>``.

        Drives the job-control buttons (pause / resume / cancel). All
        WS-V2 Studio bundles expose this route with the same shape:
        ``pausePrint`` → ``action=pause``, resume = ``start``,
        cancel = ``stop``. The legacy ``set_mode("P_PAUSE")`` path used
        ``/v1/device/mode`` which is reserved for IDLE / AUTOFOCUS /
        MEASURE transitions and rejected the job verbs with
        ``code 1: failed`` on F2 Ultra UV.
        """
        return await self.request(
            self.PATH_PROCESSING_STATE,
            "PUT",
            params={"action": action},
            data={},
        )

    async def set_mode(self, mode: str) -> dict[str, Any]:
        """PUT to ``/v1/device/mode`` to transition the device mode.

        Used for ``P_IDLE`` / ``P_AUTOFOCUS`` / ``P_MEASURE`` device
        states. Job control (pause / resume / cancel) lives on
        ``/v1/processing/state`` instead — see
        :meth:`set_processing_state`.
        """
        return await self.request(
            "/v1/device/mode",
            "PUT",
            data={"mode": mode},
        )

    async def _poll_focus(self) -> None:
        """Read the laser-head Z, as Studio's ``getZ`` (only reads)."""
        try:
            r = await self.request(PATH_FOCUS_CONTROL, "POST", data={"action": "coord"})
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 focus read failed: %s", err)
            return
        z = r.get("value") if isinstance(r, dict) else None
        if isinstance(z, (int, float)) and not isinstance(z, bool):
            self._latest["focus_thickness"] = focus_thickness_from_z(float(z))
            self._focus_known = True

    def focus_refusal(self) -> str | None:
        """Why Studio would refuse a focus move now, or None."""
        status = self._latest.get("status")
        # Studio offers autofocus and manual focus only with the surface
        # lens: with the inner engraving lens the job sets the height from
        # the material's size, its refractive index and the inner
        # engraving calibration.
        lens = self._latest.get("engraving_lens")
        if lens == "small":
            return (
                "the inner engraving lens is in; with it the job sets the "
                "height from the material's size"
            )
        if lens == "none":
            return "no engraving lens is in"
        if self._device_mode == "P_AUTOFOCUS":
            return "the laser is focusing"
        if self._device_mode in ("P_MEASURE", "P_WORKING", "P_WORK", "P_PAUSE"):
            return "the laser is busy"
        if status in _FOCUS_BUSY:
            return "the laser is busy"
        if isinstance(status, XtoolStatus) and status.value.startswith("error"):
            return "the laser reports an error"
        return None

    async def focus_to(self, thickness: float) -> float:
        """Move the focus to a material thickness, as Studio's manual focus.

        Studio switches the laser to autofocus mode and sends ``goTo``
        with Z = thickness + 6. The laser returns to idle by itself when
        the move ends. Nothing is stored on the laser.
        """
        target = round_focus(min(max(thickness, FOCUS_MIN), FOCUS_MAX))
        await self.set_mode("P_AUTOFOCUS")
        await self.request(
            PATH_FOCUS_CONTROL, "POST",
            data={"action": "goTo", "z": target + FOCUS_Z_OFFSET, "stopFirst": 1},
            timeout=60.0,
        )
        return target

    async def autofocus(self) -> None:
        """Start the laser's autofocus, as Studio's Autofocus button does.

        Studio switches the laser to autofocus mode and sends
        ``auto_start``; the laser measures the material and moves the
        focus itself (the same as its own button). The new height comes
        with the Z push. Nothing is stored on the laser.
        """
        sleeping = self._latest.get("status") == XtoolStatus.SLEEPING
        await self.set_mode("P_AUTOFOCUS")
        if sleeping:
            await asyncio.sleep(0.3)  # Studio waits as long after a wake
        await self.request(
            PATH_FOCUS_CONTROL, "POST", data={"action": "auto_start"}, timeout=10.0,
        )

    async def parts_control(
        self, mcode: str, prefix: bytes, timeout: float = 6.0,
    ) -> str | None:
        """Tunnel an M-code to a BT accessory through ``/v1/parts/control``.

        Body shape: ``{link:"uart485", data_b64:<F0F7-encoded>}``.
        Response carries the F0F7-framed reply under the same
        ``data_b64`` field. Returns the inner payload (stripped of
        the leading M-code token) or ``None`` on failure.
        """
        from ..accessories import encode_f0f7, decode_f0f7

        encoded = encode_f0f7(mcode, prefix)
        _LOGGER.debug(
            "V2 parts_control TX mcode=%r prefix=%r b64=%s",
            mcode, prefix, encoded,
        )
        try:
            result = await self.request(
                "/v1/parts/control",
                "POST",
                data={"link": getattr(self._model, "accessory_link", "uart485"), "data_b64": encoded},
                timeout=timeout,
            )
        except Exception as err:
            _LOGGER.debug("V2 parts_control %s failed: %s", mcode, err)
            return None
        if not isinstance(result, dict):
            _LOGGER.debug(
                "V2 parts_control %r: non-dict reply %r", mcode, result,
            )
            return None
        reply_b64 = result.get("data_b64")
        if not isinstance(reply_b64, str) or not reply_b64:
            _LOGGER.debug(
                "V2 parts_control %r: no data_b64 in reply %r",
                mcode, result,
            )
            return None
        decoded = decode_f0f7(reply_b64, mcode)
        _LOGGER.debug(
            "V2 parts_control RX mcode=%r decoded=%r", mcode, decoded,
        )
        return decoded

    async def camera_snap(self, camera_name: str = "main") -> bytes | None:
        """Capture a JPEG snapshot from one of the device's cameras.

        V2 camera capture is a two-step flow per the Studio bundle's
        ``captureGlobalImage`` definition:

        1. ``GET /v1/camera/snap?name=<camera-name>`` on the
           instruction channel returns ``{filename:"<path>"}``.
           Firmware-canonical names: the F2 family
           (GS004/006/007/009) + HJ003 (MetalFab) expose ``main``
           + ``deep``; F1 Ultra V2 (GS003) is single ``main``; the
           P-family carries the legacy ``overview`` / ``closeup``
           names through.
        2. :meth:`_download_file_stream` runs Studio's binary
           sliding-window file-transfer protocol against
           ``PUT /v1/filetransfer/download`` + the ``function=
           file_stream`` WS + ``PUT /v1/filetransfer/finish``.
        """
        # No photo while the laser is not connected: a request would only
        # wait for its timeout, and requests would pile up behind it.
        if not self._connected:
            return None
        # A request for a camera whose photo is already coming gets that
        # photo, so requests never queue up: at most one photo per
        # camera is waiting or being taken.
        pending = self._camera_pending
        task = pending.get(camera_name)
        if task is None:
            task = asyncio.ensure_future(self._camera_snap_locked(camera_name))
            pending[camera_name] = task
            task.add_done_callback(
                lambda done, name=camera_name: pending.pop(name, None)
                if pending.get(name) is done else None
            )
        # Shielded: a viewer that goes away does not cancel the photo
        # another request is waiting for.
        return await asyncio.shield(task)

    async def _camera_snap_locked(self, camera_name: str) -> bytes | None:
        # One photo at a time: each one opens its own file transfer,
        # and live views of both lenses would otherwise overlap them.
        queued = time.monotonic()
        async with self._camera_lock:
            started = time.monotonic()
            image = await self._camera_snap(camera_name)
        _LOGGER.debug(
            "V2 camera_snap %s: %s bytes, waited %.2f s, took %.2f s",
            camera_name, len(image) if image else 0,
            started - queued, time.monotonic() - started,
        )
        return image

    async def camera_calibration_file(self) -> bytes | None:
        """Download the laser's camera calibration (``global_calib.json``).

        Studio's ``downLoadConfig`` reads it with a file transfer of
        type 3 and the bare file name. The camera lock keeps it from
        overlapping a photo's transfer.
        """
        async with self._camera_lock:
            try:
                blob = await self._download_file_stream(
                    "global_calib.json", file_type=3,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("V2 camera calibration download failed: %s", err)
                return None
        _LOGGER.debug(
            "V2 camera calibration: %s bytes", len(blob) if blob else 0,
        )
        return blob or None

    async def _camera_snap(self, camera_name: str) -> bytes | None:
        if camera_name in getattr(self._model, "camera_stills_from_live", ()):
            return None
        stream = dict(getattr(self._model, "camera_photo_streams", ())).get(camera_name)
        try:
            if stream is not None:
                # Studio's P3 cameraNearSnap / cameraUpsideSnap
                snap = await self.request(
                    WSV2_PATH_CAMERA_IMAGE, "GET", data={"stream": stream}, timeout=15.0,
                )
            else:
                snap = await self.request(
                    self.PATH_CAMERA_SNAP,
                    "GET",
                    params={"name": camera_name},
                    timeout=15.0,
                )
        except Exception as err:
            _LOGGER.debug("V2 camera_snap %s failed: %s", camera_name, err)
            return None
        if not isinstance(snap, dict):
            return None
        filename = snap.get("filename")
        if not isinstance(filename, str) or not filename:
            _LOGGER.debug(
                "V2 camera_snap %s: no filename in response %s",
                camera_name, snap,
            )
            return None

        try:
            blob = await self._download_file_stream(filename, file_type=5)
        except Exception as err:
            _LOGGER.debug(
                "V2 camera_snap %s: file_stream download failed: %s",
                camera_name, err,
            )
            return None

        return blob if blob else None

    # ── reader / heartbeat loops ──────────────────────────────────────

    async def _reader_loop(self) -> None:
        ws = self._ws_instr
        if ws is None:
            return
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    self._handle_binary(msg.data)
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    _LOGGER.debug(
                        "V2 RX TEXT (unexpected on V2): %d chars",
                        len(msg.data) if isinstance(msg.data, str) else 0,
                    )
                    # V2 firmware doesn't normally send TEXT frames, but
                    # tolerate them in case a debug/firmware build does.
                    self._handle_text(msg.data)
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSED,
                    aiohttp.WSMsgType.ERROR,
                    aiohttp.WSMsgType.CLOSING,
                ):
                    _LOGGER.info(
                        "V2 WS closed by peer (msg.type=%s, close_code=%s, reason=%r)",
                        msg.type,
                        getattr(ws, "close_code", None),
                        getattr(ws, "_close_message", None),
                    )
                    break
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("V2 reader loop exited: %s", err)
        finally:
            self._connected = False

    def _heartbeat_frame(self) -> bytes:
        """Studio's HEART_MESSAGE ping as a frame."""
        # Field order matches Studio's HEART_MESSAGE template
        # spread by ``{...HEART_MESSAGE, timestamp: Date.now()}``:
        # type, method, url, transactionId, data, params, timestamp.
        payload = {
            "type": "request",
            "method": "GET",
            "url": "/v1/user/ping",
            "transactionId": WSV2_PING_TRANSACTION_ID,
            "data": {},
            "params": {},
            "timestamp": int(time.time() * 1000),
        }
        if self._session_token:
            payload["sessionToken"] = self._session_token
        return _encode_frame(_json_compact(payload).encode("utf-8"))

    async def _media_heartbeat(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Studio's heartbeat on the media socket as well: the laser closes
        a socket that sends nothing for about a minute, which ended the
        live video every minute."""
        with contextlib.suppress(ConnectionError):
            while not ws.closed:
                await asyncio.sleep(WSV2_HEARTBEAT_SECONDS)
                await ws.send_bytes(self._heartbeat_frame())

    async def _heartbeat_loop(self) -> None:
        """Studio HEART_MESSAGE ping every ``WSV2_HEARTBEAT_SECONDS``.

        Studio's worker fires `/v1/user/ping` with the fixed
        transactionId 65510 and starts a pong-timeout watchdog
        (`heartbeatTimeout`). If no response arrives within the window
        the connection is closed and a reconnect is scheduled. We
        mirror that behaviour: a missed pong tears down the WS so the
        coordinator's ``_async_update_data`` reconnects on the next
        poll.
        """
        try:
            while self._connected:
                await asyncio.sleep(WSV2_HEARTBEAT_SECONDS)
                if self._ws_instr is None or self._ws_instr.closed:
                    return
                self._heartbeat_pending = asyncio.Future()
                try:
                    await self._ws_instr.send_bytes(self._heartbeat_frame())
                except Exception as err:
                    _LOGGER.debug("V2 heartbeat send failed: %s", err)
                    self._heartbeat_pending = None
                    asyncio.create_task(self._close_quiet())
                    return
                try:
                    response = await asyncio.wait_for(
                        self._heartbeat_pending,
                        timeout=WSV2_HEARTBEAT_TIMEOUT,
                    )
                    if isinstance(response, dict) and _is_auth_rejection(
                        response.get("code"), response.get("msg") or response.get("message"),
                    ):
                        # The session is no longer valid: a new connection
                        # runs the handshake again (and pairs if needed)
                        _LOGGER.info("V2 heartbeat refused — reconnecting %s", self.host)
                        asyncio.create_task(self._close_quiet())
                        return
                except asyncio.TimeoutError:
                    _LOGGER.info(
                        "V2 heartbeat timeout (%.1fs) — closing %s",
                        WSV2_HEARTBEAT_TIMEOUT, self.host,
                    )
                    asyncio.create_task(self._close_quiet())
                    return
                except ConnectionError:
                    return
                finally:
                    self._heartbeat_pending = None
        except asyncio.CancelledError:
            raise

    def _dispatch_event(self, event: dict[str, Any]) -> None:
        # Responses carry ``type:"response"`` and a numeric
        # ``transactionId`` either at top-level or nested under
        # ``data.transactionId`` (Studio's dispatcher checks both).
        if event.get("type") == "response":
            # Studio's matcher accepts any JS number for ``transactionId``
            # — Python's ``json`` returns int for whole numbers, but we
            # tolerate float / numeric-string variants defensively in
            # case some firmware revision encodes them differently.
            def _coerce_txn(value: Any) -> int | None:
                if isinstance(value, bool):
                    return None
                if isinstance(value, int):
                    return value
                if isinstance(value, float) and value.is_integer():
                    return int(value)
                if isinstance(value, str) and value.isdigit():
                    return int(value)
                return None

            txn = _coerce_txn(event.get("transactionId"))
            if txn is None:
                inner = event.get("data")
                if isinstance(inner, dict):
                    txn = _coerce_txn(inner.get("transactionId"))
            if txn is not None:
                if txn == WSV2_PING_TRANSACTION_ID:
                    if (
                        self._heartbeat_pending is not None
                        and not self._heartbeat_pending.done()
                    ):
                        self._heartbeat_pending.set_result(event)
                    return
                pending = self._pending.pop(txn, None)
                if pending is not None and not pending.future.done():
                    pending.future.set_result(event)
                return
        # Otherwise treat as a push event.
        self._dispatch_push(event)
        # Signal the coordinator that ``_latest`` may carry fresh
        # state — let it drain into ``coordinator.data`` and re-render
        # entities immediately, instead of waiting up to one full
        # poll cycle (5 s) for the next ``poll_state`` drain.
        notify = self._push_notify
        if notify is not None:
            try:
                notify()
            except Exception as err:
                _LOGGER.debug("V2 push_notify callback failed: %s", err)

    def _handle_text(self, raw: str) -> None:
        """TEXT-frame fallback (rare on V2 firmware)."""
        try:
            event = json.loads(raw)
        except Exception:
            return
        if isinstance(event, dict):
            self._dispatch_event(event)

    def _handle_binary(self, raw: bytes) -> None:
        """Decode CRC-wrapped V2 frames; aggregate across WS messages."""
        _LOGGER.debug(
            "V2 RX binary chunk len=%d head=%s",
            len(raw), raw[:16].hex(),
        )
        self._rx_buffer.extend(raw)
        frames, remainder = _decode_frames(bytes(self._rx_buffer))
        if not frames and len(self._rx_buffer) > 0:
            _LOGGER.debug(
                "V2 RX no complete frame yet, buffer=%d bytes",
                len(self._rx_buffer),
            )
        self._rx_buffer = bytearray(remainder)
        for protocol_type, payload in frames:
            if protocol_type != WSV2_PROTOCOL_JSON:
                _LOGGER.debug(
                    "V2 ignored frame protocol_type=%d len=%d",
                    protocol_type, len(payload),
                )
                continue
            try:
                event = json.loads(payload.decode("utf-8"))
            except Exception as err:
                _LOGGER.debug(
                    "V2 RX JSON parse failed: %s (%d bytes)",
                    err, len(payload),
                )
                continue
            _LOGGER.debug(
                "V2 RX event type=%s url=%s txn=%s",
                event.get("type"), event.get("url"),
                event.get("transactionId"),
            )
            if isinstance(event, dict):
                self._dispatch_event(event)

    # ── push event dispatcher ─────────────────────────────────────────

    def _dispatch_push(self, event: dict[str, Any]) -> None:
        url = event.get("url") or ""
        if url and not url.startswith("/"):
            url = "/" + url
        url = _WSV2_PUSH_URL_ALIASES.get(url, url)
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        module = data.get("module")
        typ = data.get("type")
        info = data.get("info")

        _LOGGER.debug(
            "V2 push url=%s module=%s type=%s info=%r",
            url, module, typ, _redact(info),
        )
        self._note_status_push(module, typ)

        # BT-accessory live status — wire shape not yet decoded; logged
        # explicitly so a future debug-log capture can drive the
        # connect/disconnect handler. Keep dispatching normally so any
        # downstream processing can run once we add it.
        if url == "/accessory/status":
            _LOGGER.debug(
                "V2 /accessory/status push (RAW): event=%r",
                _redact(event),
            )

        if url == "/work/mode" and module == "STATUS_CONTROLLER" and typ == "MODE_CHANGE":
            mode = ""
            if isinstance(info, dict):
                mode = str(info.get("mode") or "").upper()
                if mode:
                    self._device_mode = mode
                if info.get("taskId") is not None:
                    self._latest["task_id"] = info["taskId"]
                # Only overwrite working_mode when the push carries a
                # non-empty subMode — empty strings (idle / paused
                # transitions) would otherwise blank the entity.
                sub = info.get("subMode")
                if sub:
                    self._latest["working_mode"] = str(sub)
                temp_humidity = info.get("tempHumidty")
                if isinstance(temp_humidity, dict):
                    ambient_temp = temp_humidity.get("temp")
                    if isinstance(ambient_temp, (int, float)):
                        self._latest["ambient_temp"] = float(ambient_temp)
                    ambient_humidity = temp_humidity.get("humity")
                    if isinstance(ambient_humidity, (int, float)):
                        self._latest["ambient_humidity"] = float(ambient_humidity)
                ink_bottle = info.get("inkBottle")
                if isinstance(ink_bottle, dict):
                    for src, dst in (
                        ("ink_c", "ink_cyan"),
                        ("ink_k", "ink_black"),
                        ("ink_m", "ink_magenta"),
                        ("ink_w", "ink_white"),
                        ("ink_y", "ink_yellow"),
                    ):
                        value = ink_bottle.get(src)
                        if isinstance(value, str) and value:
                            self._latest[dst] = value
                water_bottle = info.get("waterBottle")
                if isinstance(water_bottle, dict):
                    for src, dst in (
                        ("clean_water_bottle", "clean_water"),
                        ("waste_water_bottle", "waste_water"),
                    ):
                        value = water_bottle.get(src)
                        if isinstance(value, str) and value:
                            self._latest[dst] = value
                heater = info.get("heater")
                if isinstance(heater, dict):
                    connect_state = heater.get("connectState")
                    if isinstance(connect_state, str) and connect_state.strip():
                        self._latest["heater_connected"] = (
                            connect_state.strip().lower() == "connected"
                        )
            self._note_mode(mode)
            mapped = map_wsv2_mode(
                mode, info.get("subMode") if isinstance(info, dict) else ""
            )
            if mapped is not None:
                self._latest["status"] = mapped
            # The P3 sends no /work/result: the job's duration comes with
            # the mode change to P_WORK_DONE.
            if (
                mode == "P_WORK_DONE"
                and isinstance(info, dict)
                and info.get("timeUse") is not None
            ):
                task_id = str(self._latest.get("task_id") or "")
                try:
                    secs = int(info["timeUse"])
                    self._latest["task_time"] = secs
                    self._latest["last_job_time_seconds"] = secs
                except (TypeError, ValueError):
                    secs = None
                attrs: dict[str, Any] = {"task_id": task_id} if task_id else {}
                if secs is not None:
                    attrs["duration"] = secs
                self._maybe_emit_job_event("finished", task_id, attrs or None)

        elif url == "/device/status" and module == "STATUS_CONTROLLER":
            info_str = str(info).lower() if info is not None else ""
            task_id = str(self._latest.get("task_id") or "")
            if typ == "WORK_PREPARED":
                self._latest["status"] = (
                    XtoolStatus.FRAMING if info_str == "framing"
                    else XtoolStatus.PROCESSING_READY
                )
            elif typ == "WORK_STARTED":
                is_framing = info_str == "framing"
                self._latest["status"] = (
                    XtoolStatus.FRAMING if is_framing
                    else XtoolStatus.PROCESSING
                )
                # Emit the job lifecycle event directly here rather
                # than waiting for the coordinator's poll-cycle
                # transition detector — fast jobs (a few seconds)
                # complete entirely between two poll cycles and the
                # coordinator's snapshot misses the IDLE→PROCESSING
                # edge, so the Job event entity would stay Unknown.
                if not is_framing:
                    self._maybe_emit_job_event(
                        "started", task_id,
                        {"task_id": task_id} if task_id else None,
                    )
                else:
                    self._maybe_emit_job_event(
                        "framing_started", task_id, None,
                    )
            elif typ == "WORK_FINISHED":
                is_framing = info_str == "framing"
                self._latest["status"] = (
                    XtoolStatus.IDLE if is_framing
                    else XtoolStatus.FINISHED
                )
                if is_framing:
                    self._maybe_emit_job_event(
                        "framing_finished", task_id, None,
                    )

        elif url == "/work/result" and module == "WORK_RESULT" and typ == "WORK_FINISHED":
            # ``result`` is ``success`` or ``failed``. A job a power cut
            # stopped is reported as failed after the laser boots, with
            # ``timeUse`` 0; the Status then follows the work mode.
            failed = isinstance(info, dict) and info.get("result") == "failed"
            if not failed:
                self._latest["status"] = XtoolStatus.FINISHED
            task_id = str(self._latest.get("task_id") or "")
            duration: int | None = None
            if isinstance(info, dict):
                if info.get("timeUse") is not None:
                    try:
                        # ``timeUse`` arrives in **seconds**, not
                        # milliseconds — verified against an F2UV
                        # 1h57m job that ran 12:59:45 → 14:57:28
                        # and reported ``timeUse: 7028`` ≈ 7063 s
                        # wall-clock.
                        secs = int(info["timeUse"])
                        duration = secs
                        if not failed:
                            self._latest["task_time"] = secs
                            self._latest["last_job_time_seconds"] = secs
                    except (TypeError, ValueError):
                        pass
                if info.get("taskId") is not None:
                    self._latest["task_id"] = info["taskId"]
                    task_id = str(info["taskId"])
            self._maybe_emit_job_event(
                "failed" if failed else "finished", task_id,
                {"task_id": task_id, "duration": duration},
            )

        elif url == "/gap/status" and module == "GAP":
            if typ == "OPEN":
                self._latest["cover_open"] = True
            elif typ == "CLOSE":
                self._latest["cover_open"] = False

        elif module == "CJ_CHECK" and typ == "MODE_CHANGE":
            # The engraving lens changed (Studio's LENS push: the lens
            # type in info, as its cj_check read gives it)
            if info in ("none", "small", "big"):
                self._latest["engraving_lens"] = info

        elif url == "/drawer/status" and module == "DRAWER":
            if typ == "OPEN":
                self._latest["drawer_open"] = True
            elif typ == "CLOSE":
                self._latest["drawer_open"] = False

        elif url == "/machine_lock/status" and module == "MACHINE_LOCK":
            # Device emits OPEN when unlocked, CLOSE when locked.
            if typ == "OPEN":
                self._latest["machine_lock"] = False
            elif typ == "CLOSE":
                self._latest["machine_lock"] = True

        elif (
            url in ("/emergency/status", "/emergency_stop/status")
            and module == "EMERGENCY_STOP"
        ):
            # Two URL spellings exist in the wild: HJ003 (MetalFab)
            # emits ``/emergency/status``; the F-series (GS002/003/
            # 005/006/007/009) firmware emits ``/emergency_stop/
            # status``. Payload is identical — ``VOLTAGE_TRIGGER``
            # when the e-stop button is pressed, ``RESUME`` when
            # released.
            if typ in ("VOLTAGE_TRIGGER", "TRIGGER"):
                self._latest["status"] = XtoolStatus.ERROR_LIMIT
                self._latest["alarm_present"] = True
                self._pending_events.append(
                    ("error", "emergency_stop",
                     {"raw_type": str(typ), "url": url}),
                )
            elif typ == "RESUME":
                self._latest["alarm_present"] = False

        elif url == "/fire/alarm" and module == "FIRE_RECOGNITION":
            # Vision-based flame detection — separate channel from
            # the polled ``state.alarm_present`` (which only catches
            # the IR sensor) and from ``/emergency_stop/status``.
            # Trigger the dedicated fire-warning event entity.
            self._latest["alarm_present"] = True
            self._pending_events.append(
                ("fire_warning", "triggered",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/temperature/alarm":
            self._pending_events.append(
                ("error", "temperature",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/gyro/alarm":
            self._pending_events.append(
                ("error", "gyro",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/laser_head/value" and module == "LASER_HEAD" and typ == "MODE_CHANGE":
            # Sent after every Z move (autofocus, manual focus).
            z = info.get("z") if isinstance(info, dict) else None
            if isinstance(z, (int, float)) and not isinstance(z, bool):
                self._latest["focus_thickness"] = focus_thickness_from_z(float(z))

        elif url == "/laser_head/alarm":
            # Distinct from the ``/laserhead/status BUSY/IDLE`` push
            # (which is just a state flag) — this is a fault.
            self._pending_events.append(
                ("error", "laser_head_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/z_axis/alarm":
            self._pending_events.append(
                ("error", "z_axis_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/u_axis/alarm":
            self._pending_events.append(
                ("error", "u_axis_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/conveyor/alarm":
            self._pending_events.append(
                ("error", "conveyor_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/boards/alarm":
            # Aggregate board-side fault — distinct from
            # ``/board/link CONNECT`` (the accessory-attached push).
            self._pending_events.append(
                ("error", "board_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/camera/alarm":
            self._pending_events.append(
                ("error", "camera_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/bluetooth_dongle/alarm":
            self._pending_events.append(
                ("error", "dongle_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/udisk/alarm":
            self._pending_events.append(
                ("error", "udisk_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/machine_lock_for_md/alarm":
            self._pending_events.append(
                ("error", "machine_lock_md_fault",
                 {"raw_type": str(typ), "info": info}),
            )

        elif url == "/device/info" and module == "MACHINE_INFO" and typ == "INFO":
            # MetalFab returns an empty body from GET
            # /v1/device/machineInfo and only emits the real device
            # info via this push (after the WS opens). Latch the
            # fields the integration's DeviceInfo cares about so the
            # device-card title + firmware-version show up.
            if isinstance(info, dict):
                if info.get("deviceName"):
                    self._latest["device_name"] = info["deviceName"]
                if info.get("sn"):
                    self._latest["serial_number"] = info["sn"]
                if info.get("mac") and not self._wrong_machine_info_mac():
                    self._latest["mac_address"] = info["mac"]
                self._latch_worktime(info)
                fw = info.get("firmware") or {}
                if isinstance(fw, dict):
                    pkg = (
                        fw.get("package_version")
                        or fw.get("master_rk3568_mainservice")
                        or fw.get("master_h3_laserservice")
                    )
                    if pkg:
                        self._latest["firmware_version"] = pkg

        elif url == "/accessory/status" and module == "DEVID_MCODE":
            # Stream of M-code-payload updates from paired BT
            # accessories. ``info`` carries ``{devId, mcode}`` —
            # ``mcode`` is the same shape Studio's ``triggerReport``
            # / per-accessory info-poll handlers return, e.g.
            # ``"M9064 A1 B3 C4 D0 S0"`` for a DuctFanV3 gear push.
            # We hand off to a per-M-code parser and queue the
            # resulting fields for the coordinator's accessory
            # state-merge step.
            if isinstance(info, dict):
                mcode = info.get("mcode") or ""
                if isinstance(mcode, str) and mcode.strip():
                    head, _, body = mcode.strip().partition(" ")
                    parsed = _parse_accessory_push(head, body)
                    if parsed:
                        self._pending_accessory_updates.append((head, parsed))
                    else:
                        _LOGGER.debug(
                            "V2 /accessory/status: no parser for %s — "
                            "raw=%r", head, mcode,
                        )

        elif url == "/button/status" and module == "BUTTON":
            normalised = _normalise_button_event(typ)
            if normalised:
                self._pending_events.append(
                    ("button", normalised, {"raw_type": str(typ), "info": info}),
                )
            else:
                _LOGGER.debug(
                    "V2 BUTTON push with unmapped type=%r info=%r — ignored",
                    typ, info,
                )

        elif url == "/device/config" and module == "DEVICE_CONFIG" and typ == "INFO":
            # Mirrors the BassXT push handler: when the device
            # broadcasts its config blob, latch every relevant field
            # into ``_latest`` so the next poll cycle pushes it into
            # ``XtoolDeviceState``.
            if isinstance(info, dict):
                _config_keys = (
                    ("flameAlarm",          "flame_alarm_v2_enabled"),
                    ("beepEnable",          "beep_enabled_v2"),
                    ("gapCheck",            "gap_check_enabled"),
                    ("machineLockCheck",    "machine_lock_check_enabled"),
                    ("autoSleepEnable",     "auto_sleep_enable"),
                    ("fillLightBrightFront","fill_light_a"),
                    ("fillLightBrightBack", "fill_light_b"),
                    # F2 family V2 firmware reuses ``purifierTimeout`` as
                    # the "Exhaust time after processing" knob — Studio's
                    # ``setFanSmokeExhaustTime`` writes it. Mirror into
                    # both legacy state fields so REST-era purifier
                    # entities and the V2 exhaust-fan entity both
                    # render correctly. (Issue #4 v2.5.4 retest.)
                    ("purifierTimeout",     "purifier_timeout"),
                    ("purifierTimeout",     "smoking_fan_duration"),
                    ("workingMode",         "working_mode"),
                    ("airAssistDelay",      "air_assist_close_delay"),
                    ("airassistCut",        "air_assist_gear_cut"),
                    ("airassistGrave",      "air_assist_gear_grave"),
                    ("sleepTimeout",        "sleep_timeout"),
                    ("sleepTimeoutOpenGap", "sleep_timeout_open_gap"),
                    ("printToolType",       "print_tool_type"),
                    ("mdMode",              "md_mode_enabled"),
                    # TODO v2.5.5 — entity scaffolding deferred:
                    # ("gapCheckWithKey",            "gap_check_with_key"),
                    # ("globalOffsetZ",              "global_offset_z"),
                    # ("innerZOffset",               "inner_z_offset"),
                    # ("secondOffsetFlag",           "second_offset_flag"),
                    # ("zPositionCompensateSmall",   "z_position_compensate_small"),
                )
                for src, dst in _config_keys:
                    if src in info:
                        self._latest[dst] = info[src]
                self._latch_fill_light_brightness(info)
                # ``workingMode`` is an enum string on F-series V2
                # firmware. **Polarity confirmed inverted via Issue #4
                # v2.5.4 retest**: ``NORMAL`` = Stops-when-moved on,
                # ``HANDLE`` = off (HANDLE means handheld override).
                # = off). Surface it as a bool mirror so the
                # ``stops_when_moved`` switch can render its toggle.
                if "workingMode" in info:
                    wm = str(info["workingMode"] or "").upper()
                    self._latest["stops_when_moved"] = wm == "NORMAL"

        elif module == "SMOKING_FAN" and typ in ("DEVICE_ADD", "DEVICE_REMOVE"):
            # Exhaust fan plugged in or removed (Studio sets its
            # ``smokingFanStatus`` from these).
            self._latest["smoking_fan_installed"] = typ == "DEVICE_ADD"

        elif url.startswith("/peripheral/"):
            ptype = url.removeprefix("/peripheral/")
            self._apply_peripheral_push(ptype, data, info, typ)

        elif url == "/laser_head/status" and module == "LASER_HEAD":
            # UV laser ready and laser temperature, followed by
            # ``_note_status_push`` for the Status.
            pass

        else:
            _LOGGER.debug("V2 unhandled push event: %s", event)

    def _maybe_emit_job_event(
        self,
        event_kind: str,
        task_id: str,
        attrs: dict[str, Any] | None,
    ) -> None:
        """Emit a Job lifecycle event from the push handler, deduping
        against repeat firings for the same task within one job cycle.

        The coordinator's poll-cycle transition detector still handles
        ``paused`` / ``resumed`` / ``cancelled`` (those are slow user
        actions that survive a 5-s poll gap). Push-driven
        ``started`` / ``finished`` / ``framing_*`` lives here so fast
        jobs that complete within a single poll cycle still surface a
        Job event.
        """
        key = (task_id, event_kind)
        if self._last_push_job_event == key:
            return
        self._last_push_job_event = key
        self._pending_events.append(("job", event_kind, attrs))

    def _apply_peripheral_push(
        self,
        ptype: str,
        data: dict[str, Any],
        info: Any,
        typ: Any,
    ) -> None:
        """Translate a `/peripheral/<type>` push into a `_latest` cache key.

        Pattern across V2 firmware: peripheral push events carry their
        boolean / numeric / text state in `info` (often as a string
        like ``"on"``/``"off"``). Each peripheral-type maps to one
        ``XtoolDeviceState`` field in the table below.
        """
        is_on = None
        if isinstance(info, str):
            is_on = info.lower() == "on"
        elif isinstance(info, bool):
            is_on = info
        elif isinstance(info, dict):
            v = info.get("state") or info.get("value")
            if isinstance(v, str):
                is_on = v.lower() == "on"
            elif isinstance(v, bool):
                is_on = v

        # Boolean peripherals — straight passthrough
        bool_map = {
            "cooling_fan":     "cooling_fan_running",
            "smoking_fan":     "smoking_fan_running",
            "uv_fire_sensor":  "uv_fire_alarm",
            "water_pump":      "water_pump_running",
            "water_line":      "water_line_ok",
            "drawer":          "drawer_open",
            "cpu_fan":         "cpu_fan_running",
        }
        if ptype in bool_map and is_on is not None:
            self._latest[bool_map[ptype]] = is_on
            return

        # Numeric peripherals — value in info.value / info.temp / info.flow
        if isinstance(info, dict):
            if ptype == "water_tmp":
                v = info.get("temp") or info.get("value")
                if isinstance(v, (int, float)):
                    self._latest["water_temperature"] = float(v)
            elif ptype == "water_flow":
                v = info.get("flow") or info.get("value")
                if isinstance(v, (int, float)):
                    self._latest["water_flow"] = float(v)
            elif ptype == "digital_screen":
                v = info.get("brightness") or info.get("value")
                if isinstance(v, (int, float)):
                    self._latest["display_brightness"] = int(v)
            elif ptype == "gyro":
                for axis in ("x", "y", "z"):
                    v = info.get(axis)
                    if isinstance(v, (int, float)):
                        self._latest[f"gyro_{axis}"] = float(v)
            elif ptype == "laser_head":
                for src, dst in (("x", "position_x"), ("y", "position_y"),
                                 ("z", "position_z")):
                    v = info.get(src)
                    if isinstance(v, (int, float)):
                        self._latest[dst] = float(v)
            elif ptype == "ir_measure_distance":
                v = info.get("distance") or info.get("value")
                if isinstance(v, (int, float)):
                    self._latest["last_distance_mm"] = float(v)
            elif ptype == "fill_light":
                # Dual-channel push: ``{front: N, back: N}`` on F2
                # family. Legacy single-channel models still send
                # ``{brightness: N}`` (mirror onto both channels).
                front = info.get("front")
                back = info.get("back")
                if isinstance(front, (int, float)):
                    self._latest["fill_light_a"] = int(front)
                if isinstance(back, (int, float)):
                    self._latest["fill_light_b"] = int(back)
                if front is None and back is None:
                    v = info.get("brightness") or info.get("value")
                    if isinstance(v, (int, float)):
                        self._latest["fill_light_a"] = int(v)
                        self._latest["fill_light_b"] = int(v)
            else:
                _LOGGER.debug(
                    "V2 unhandled peripheral push type=%r info=%r — please "
                    "report so the field can be wired through",
                    ptype, info,
                )

    # ── XtoolProtocol contract ────────────────────────────────────────

    async def get_version(self) -> str | None:
        try:
            data = await self.request(self.PATH_DEVICE_INFO, "GET")
        except Exception:
            return self._latest.get("firmware_version")
        firmware = data.get("firmware") if isinstance(data, dict) else None
        if isinstance(firmware, dict):
            ver = (
                firmware.get("package_version")
                or firmware.get("master_h3_laserservice")
                or ""
            )
            self._latest["firmware_version"] = ver
            return ver or None
        return None

    def _latch_worktime(self, data: dict[str, Any]) -> None:
        """Cache machineInfo's ``worktime`` (seconds) as the working time.

        Only used while ``/v1/device/statistics`` has given no time, so
        the statistics value stays the source where it exists.
        """
        v = data.get("worktime")
        if (
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and not self._statistics_has_time
        ):
            self._latest["working_seconds"] = int(v)

    def _wrong_machine_info_mac(self) -> bool:
        model = getattr(self, "_model", None)
        return bool(getattr(model, "has_wrong_machine_info_mac", False))

    async def get_device_info(self) -> DeviceInfo:
        info = DeviceInfo()
        try:
            data = await self.request(self.PATH_DEVICE_INFO, "GET")
        except Exception:
            data = {}
        _LOGGER.debug("V2 %s raw response: %s", self.PATH_DEVICE_INFO, data)
        if isinstance(data, dict):
            info.device_name = (
                data.get("deviceName") or data.get("machine_name") or ""
            )
            info.serial_number = data.get("sn") or data.get("snCode") or ""
            if not self._wrong_machine_info_mac():
                info.mac_address = data.get("mac", "")
            self._latch_worktime(data)
            info.sku = str(data.get("sku") or "")
            info.machine_style = str(data.get("machineStyle") or "")
            firmware = data.get("firmware") or {}
            if isinstance(firmware, dict):
                info.main_firmware = (
                    firmware.get("package_version")
                    or firmware.get("master_rk3568_mainservice")
                    or firmware.get("master_h3_laserservice")
                    or ""
                )
            laser_power = data.get("laserPower")
            if isinstance(laser_power, list) and laser_power:
                try:
                    watts = int(laser_power[0])
                except (TypeError, ValueError):
                    watts = 0
                # laserType may be a string ("CO2") or a list
                # (["RED","BLUE"] on F1 Ultra). Pass it through so
                # ``LaserInfo.type_name`` returns the device's own
                # label instead of the legacy numeric fallback.
                raw_lt = data.get("laserType")
                lt_str = ""
                if isinstance(raw_lt, str) and raw_lt:
                    lt_str = raw_lt
                elif isinstance(raw_lt, list) and raw_lt:
                    lt_str = " + ".join(str(t) for t in raw_lt if t)
                info.laser = LaserInfo(
                    power_watts=watts, laser_type_name=lt_str,
                )

            # Hardware board revision, e.g. "V8" from {h3:"V8", ...}
            hardware = data.get("hardware")
            if isinstance(hardware, dict):
                for key in ("h3", "rk3568", "main"):
                    val = hardware.get(key)
                    if val and str(val) != "0.00":
                        info.hardware_version = str(val)
                        break

        # MetalFab firmware returns an empty body for the GET — the
        # real machineInfo arrives via the `/device/info MACHINE_INFO
        # INFO` push event after the WS opens. Fall back to whatever
        # the push handler has already cached in ``_latest``.
        if not info.device_name:
            info.device_name = self._latest.get("device_name", "")
        if not info.serial_number:
            info.serial_number = self._latest.get("serial_number", "")
        if not info.mac_address:
            info.mac_address = self._latest.get("mac_address", "")
        if not info.main_firmware:
            info.main_firmware = self._latest.get("firmware_version", "")

        # Cache for later poll cycles
        self._latest["device_name"] = info.device_name
        self._latest["serial_number"] = info.serial_number
        self._latest["firmware_version"] = info.main_firmware
        if info.mac_address:
            self._latest["mac_address"] = info.mac_address
        return info

    async def _poll_runtime_status(self, state: XtoolDeviceState) -> None:
        """Fetch + apply the device runtime / curMode block.

        Default URL is ``/v1/device/runtime-infos`` (F1/F2 norm). The
        response shape ``{curMode:{mode, subMode, taskId}}`` is shared
        across every V2-capable model — only the URL diverges, so
        subclasses override ``PATH_RUNTIME_INFOS`` rather than the
        whole method.
        """
        try:
            rt = await self.request(self.PATH_RUNTIME_INFOS, "GET")
        except Exception as err:
            _LOGGER.debug("V2 %s failed: %s", self.PATH_RUNTIME_INFOS, err)
            rt = {}
        if isinstance(rt, dict):
            cur_mode = rt.get("curMode") or {}
            if isinstance(cur_mode, dict):
                mode = str(cur_mode.get("mode") or "").upper()
                if mode:
                    self._device_mode = mode
                    self._note_mode(mode)
                mapped = map_wsv2_mode(mode, cur_mode.get("subMode"))
                if mapped is not None:
                    state.status = mapped
                    self._latest["status"] = mapped
                if cur_mode.get("subMode"):
                    state.working_mode = str(cur_mode["subMode"])
                if cur_mode.get("taskId"):
                    state.task_id = str(cur_mode["taskId"])
            # ``cpuTemp`` is reported in milli-degrees Celsius
            # (verified live on F2 Ultra UV firmware
            # 40.130.021.00.ht2, Issue #4 log: cpuTemp=43565 =>
            # 43.6 °C). Divide by 1000 before storing so the
            # temperature sensor reports the correct unit.
            cpu_temp = rt.get("cpuTemp")
            if isinstance(cpu_temp, (int, float)):
                cpu_temp_c = int(cpu_temp / 1000)
                state.cpu_temp = cpu_temp_c
                self._latest["cpu_temp"] = cpu_temp_c

    async def _poll_configs(self) -> None:
        """Fetch + apply the persistent config blob.

        Default uses ``GET /v1/device/configs`` (F1/F2 norm). Current
        F-series firmware (such as the F2 Ultra UV's) answers only a read
        that lists the keys it wants, in the same ``{alias, type, kv}``
        body as the PUT; an empty read is rejected with ``key 'kv' not
        found``. Firmware that returns the whole blob for an empty read
        gets one when the key list is rejected. The body that works is
        kept for the connection. P2S V2 firmware diverges: it uses
        ``GET /v1/config/get`` — that override lives in
        :class:`P2SWSV2Protocol`.
        """
        if self.PATH_CONFIGS_GET in self._unsupported_endpoints:
            return
        keys = list(CONFIG_READ_KEYS)
        if self._has_fill_light_bri():
            keys.append("fillLightBrightness")
        key_list = {"alias": "config", "type": "user", "kv": keys}
        bodies = [self._config_read_body] if self._config_read_known else [key_list, None]
        for body in bodies:
            try:
                cfg = await self.request(self.PATH_CONFIGS_GET, "GET", data=body)
            except RuntimeError as err:
                msg = str(err)
                if any(c in msg for c in ("code 1:", "code -2", "code -3", "code 404")):
                    _LOGGER.debug(
                        "V2 %s rejected a read %s (%s)",
                        self.PATH_CONFIGS_GET, "with a key list" if body else "without a body", msg,
                    )
                    continue
                return
            except Exception:
                return
            if isinstance(cfg, dict):
                self._config_read_body = body
                self._config_read_known = True
                self._apply_configs(cfg)
            return
        _LOGGER.debug(
            "V2 %s rejected by firmware — caching as unsupported", self.PATH_CONFIGS_GET,
        )
        self._unsupported_endpoints.add(self.PATH_CONFIGS_GET)

    async def _poll_laser_info(self) -> None:
        """Read the engraving lens, the Wi-Fi signal and the calibration.

        Studio's ``getLensesType`` (``cj_check``: ``fieldLensType`` is
        ``none``, ``small`` or ``big``) and ``wifi_signal_strength``
        (a POST that only reads). All of them only read. After a
        connect they are read on each poll until both answer, up to
        ``LASER_INFO_TRIES`` times, so a laser that is still booting
        does not leave them unknown until the slow cadence.
        """
        self._laser_info_tries += 1
        answered = 0
        try:
            r = await self.request(
                "/v1/peripheral/param", "GET",
                params={"type": "cj_check"}, data={"action": "get"}, timeout=8.0,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 engraving lens read failed: %s", err)
        else:
            lens = r.get("fieldLensType") if isinstance(r, dict) else None
            if lens in ("none", "small", "big"):
                self._latest["engraving_lens"] = lens
                answered += 1
        try:
            r = await self.request(
                "/v1/net/wifi_signal_strength", "POST",
                data={"name": "wlan0"}, timeout=8.0,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 Wi-Fi signal read failed: %s", err)
        else:
            dbm = r.get("wifi_signal_strength") if isinstance(r, dict) else None
            if isinstance(dbm, (int, float)) and not isinstance(dbm, bool):
                self._latest["wifi_signal"] = int(dbm)
                answered += 1
        if answered:
            self._notify_now()
        await self._read_calibration_info()
        if answered == 2 or self._laser_info_tries >= LASER_INFO_TRIES:
            self._laser_info_known = True

    async def _poll_connection(self) -> None:
        """Read the connection once per connection, before the other reads.

        It does not change while the connection is open, and reading it
        first lets the first poll after the laser powers on carry it.
        """
        self._connection_tries += 1
        if await self._read_connection():
            self._connection_known = True
            self._notify_now()
        elif self._connection_tries >= LASER_INFO_TRIES:
            self._connection_known = True

    def _notify_now(self) -> None:
        """Send what was just read to Home Assistant without waiting for
        the rest of the poll, as a push does."""
        notify = self._push_notify
        if notify is not None:
            try:
                notify()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("V2 push_notify callback failed: %s", err)

    async def _read_connection(self) -> bool:
        """Read which of the laser's interfaces has the address in use.

        ``/v1/wifi/interfaces`` lists each interface with its address
        (``[{iface: "wlan0", ip}, {iface: "usb0", ip}, ...]``). The one
        whose address Home Assistant connects to tells how it reaches
        the laser. Nothing is stored when no interface has that address.
        Returns whether the laser answered with its interface list.
        """
        try:
            r = await self.request("/v1/wifi/interfaces", "GET", timeout=8.0)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 interface read failed: %s", err)
            return False
        _LOGGER.debug("V2 interfaces: %r", r)
        if isinstance(r, dict):
            r = r.get("interfaces")
        if not isinstance(r, list):
            return False
        for item in r:
            if not isinstance(item, dict) or str(item.get("ip") or "") != self.host:
                continue
            connection = connection_of_interface(str(item.get("iface") or ""))
            if connection is not None:
                self._latest["connection"] = connection
            return True
        return True

    async def _read_calibration_info(self) -> None:
        """Read, never write, what Studio calibrated on the laser.

        For the diagnostic Calibration sensor: its state is the camera
        calibration time, and its attributes are the offsets below, as
        the laser stores them. Only GET reads of the config, so nothing
        on the laser changes. Also reads the flame record flag (a fire
        alarm photo is stored on the laser).
        """
        keys = {
            "globalOffsetZ": "global_offset_z",
            "zPositionCompensate": "z_position_compensate",
            "zPositionCompensateSmall": "z_position_compensate_small",
            "zPositionSecondCompensate": "z_position_second_compensate",
            "innerZOffset": "inner_z_offset",
            "laserOffsetUv": "laser_offset_uv",
            "laserOffsetBlue": "laser_offset_blue",
            "laserAngleBlue": "laser_angle_blue",
            "secondOffsetFlag": "second_offset_flag",
        }
        reads = [list(keys) + ["flameAlarmRecord"]]
        if self.calibration_time is None:
            reads.append(["imgConfigGlobalCalib"])
        for kv_keys in reads:
            try:
                cfg = await self.request(
                    self.PATH_CONFIGS_GET, "GET",
                    data={"alias": "config", "type": "user", "kv": kv_keys},
                    timeout=15.0,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("V2 calibration read failed: %s", err)
                continue
            kv = cfg.get("kv") if isinstance(cfg, dict) and isinstance(cfg.get("kv"), dict) else cfg
            if not isinstance(kv, dict):
                continue
            info = {
                name: calibration_value(kv[key]) for key, name in keys.items() if key in kv
            }
            if info:
                self.calibration_info = info
            if isinstance(kv.get("flameAlarmRecord"), bool):
                self._latest["flame_alarm_record"] = kv["flameAlarmRecord"]
            blob = kv.get("imgConfigGlobalCalib")
            if isinstance(blob, str):
                self.calibration_time = calibration_time(blob)

    async def poll_state(self, state: XtoolDeviceState) -> None:
        """Refresh state via V2 request endpoints + push cache."""
        if not self._connected:
            await self.connect()

        # 1. Runtime state — work mode + subMode + taskId. ``PATH_RUNTIME_INFOS``
        # is overridable: P2S V2 firmware swaps it for
        # ``/v1/device/runningStatus`` (same response shape).
        await self._poll_runtime_status(state)

        # A sleeping laser wakes when it is asked for its settings: an
        # F2 Ultra UV left Sleep 0.35 s after a configs read, while the
        # runtime, peripheral and accessory reads left it asleep. Studio
        # does not read the settings of a sleeping laser either. So the
        # slow reads wait while it sleeps, and run on the first poll
        # after it wakes (the counter starts again at 0).
        asleep = self._latest.get("status") == XtoolStatus.SLEEPING
        slow = not asleep and self._poll_counter % 6 == 0
        if (
            not asleep
            and getattr(getattr(self, "_model", None), "has_laser_info", False)
            and not self._connection_known
        ):
            await self._poll_connection()

        # 2. Peripheral aggregate via /v1/peripheral/param?type=...
        # Build the type list dynamically from the model's capability
        # flags so we don't hammer the device with queries it has no
        # peripheral for. The always-on baseline is restricted to
        # types that work without an ``action`` body on every V2
        # firmware variant we've seen — `cooling_fan`, `smoking_fan`
        # and `airassistV2` are NOT in that set (HJ003 / GS003 reject
        # them with `code -3 error action type !`).
        model = getattr(self, "_model", None)
        ptypes: list[tuple[str, dict[str, Any] | None]] = [
            ("gap", None),
            ("machine_lock", None),
        ]
        if model is not None:
            if getattr(model, "has_drawer", False):
                ptypes.append(("drawer", None))
            if getattr(model, "has_uv_fire", False):
                ptypes.append(("uv_fire_sensor", None))
            if getattr(model, "has_water_cooling", False):
                ptypes.extend([
                    ("water_pump", None),
                    ("water_line", None),
                    ("water_tmp", None),
                    ("water_flow", None),
                ])
            if getattr(model, "has_gyro", False):
                ptypes.append(("gyro", None))
            if (
                getattr(model, "has_laser_head_position", False)
                or getattr(model, "has_z_axis", False)
            ):
                # ``laser_head`` requires an explicit action — Studio
                # bundles always send `data:{action:"get_coord"}` for
                # state queries, plain GET returns `code 1: failed`.
                if getattr(model, "laser_position_put", False):
                    ptypes.append(("laser_head", {"action": "get_coord", "waitTime": 3000}))
                else:
                    ptypes.append(("laser_head", {"action": "get_coord"}))
            if getattr(model, "has_distance_measure", False):
                ptypes.append(("ir_measure_distance", None))
            if getattr(model, "has_display_screen", False):
                ptypes.append(("digital_screen", None))
            if getattr(model, "has_fill_light", False):
                ptypes.append(("fill_light", None))
            if getattr(model, "has_smoking_fan_install_state", False):
                # Studio's ``addonStatus`` read: ``state`` is
                # ``install`` or ``uninstall``.
                ptypes.append(("smoking_fan", None))
            if getattr(model, "has_ir_led", False):
                # Studio's ``controlRedLed`` reads the IR LED state
                # via ``/v1/peripheral/param?type=ir_led`` with
                # ``index:"global"``. Without this poll the Red dot
                # entity defaults to off even when the firmware
                # boots with it lit.
                ptypes.append(("ir_led", {"index": "global"}))
            if getattr(model, "has_purifier_timeout", False) or \
               getattr(model, "has_air_assist_state", False):
                ptypes.append(("ext_purifier", None))
            if getattr(model, "has_tool_heads", False) and not asleep:
                # The firmware does not push which head is fitted, only
                # that the carriage was unlocked and locked again
                # (``/laser_head/status`` drivingUnLock / drivingLock),
                # so the heads are read on every poll while awake. As
                # on the M1 Ultra's V1 firmware, both reads need
                # ``action:"get"``.
                ptypes.append(("workhead_ID", {"action": "get"}))
                if state.workhead_id == tool_heads.MULTI_FUNCTION_CARRIAGE:
                    ptypes.append(("knife_head", {"action": "get"}))

        for ptype, body in ptypes:
            if ptype in self._unsupported_peripheral_types:
                continue
            try:
                p = await self.request(
                    "/v1/peripheral/param",
                    "PUT" if ptype == "laser_head" and getattr(model, "laser_position_put", False) else "GET",
                    params={"type": ptype},
                    data=body,
                )
            except RuntimeError as err:
                msg = str(err)
                # Firmware-side rejection — type is not exposed on this
                # model. Cache it so we stop retrying every poll. The
                # set is reset on each connect so a firmware upgrade
                # gets re-probed.
                # ``knife_head`` is refused with code 1 while the axes
                # are not homed ("reset is interrupt"), so a refusal
                # does not mean the firmware lacks it.
                if ptype != "knife_head" and (
                    "code -3" in msg
                    or "code -2" in msg
                    or "code 10" in msg
                    or "code 1:" in msg
                ):
                    _LOGGER.debug(
                        "V2 peripheral type=%s rejected by firmware "
                        "(%s) — suppressing for this connection",
                        ptype, msg,
                    )
                    self._unsupported_peripheral_types.add(ptype)
                else:
                    _LOGGER.debug(
                        "V2 /v1/peripheral/param type=%s failed: %s",
                        ptype, err,
                    )
                continue
            except Exception as err:
                _LOGGER.debug(
                    "V2 /v1/peripheral/param type=%s failed: %s",
                    ptype, err,
                )
                continue
            _LOGGER.debug("V2 /v1/peripheral/param type=%s raw: %s", ptype, p)
            if not isinstance(p, dict):
                continue
            self._apply_peripheral_param(ptype, p, state)

        # 3. Configs — full config blob, slow cadence (every 6 polls ≈
        # every 30 s at 5 s base interval). Push events keep the values
        # fresh between polls. ``_poll_configs`` is overridable: P2S V2
        # firmware uses ``/v1/config/get`` with a kv-list body.
        if slow:
            await self._poll_configs()
        # The focus height is read on the same slow cadence, and also on
        # every poll until it is known (after each connect), so it shows
        # soon after the laser powers on.
        if model is not None and getattr(model, "has_focus_control", False) and (
            slow or (not asleep and not self._focus_known)
        ):
            await self._poll_focus()
        if getattr(model, "has_uv_laser_status", False) and (
            slow or (not asleep and not self._status_reads_known)
        ):
            await self._poll_status_reads()
        if getattr(model, "has_laser_info", False) and (
            slow or (not asleep and not self._laser_info_known)
        ):
            await self._poll_laser_info()

        # 4. Statistics — lifetime counters, slow cadence. Skip on every
        # poll once cached as unsupported (GS006, P2S, DT001 don't
        # expose ``/v1/device/statistics``).
        if (
            not asleep
            and self._poll_counter % 12 == 0
            and self.PATH_STATISTICS not in self._unsupported_endpoints
        ):
            try:
                stats = await self.request(self.PATH_STATISTICS, "GET")
            except RuntimeError as err:
                msg = str(err)
                if any(c in msg for c in ("code -2", "code -3", "code 10", "code 1:", "code 404")):
                    _LOGGER.debug(
                        "V2 %s rejected by firmware (%s) — caching as unsupported",
                        self.PATH_STATISTICS, msg,
                    )
                    self._unsupported_endpoints.add(self.PATH_STATISTICS)
                stats = None
            except Exception:
                stats = None
            _LOGGER.debug("V2 %s raw: %s", self.PATH_STATISTICS, stats)
            if isinstance(stats, dict):
                # Modern firmware (HJ003 / GS003 / F1U …) returns these
                # exact field names per the Studio bundle's
                # ``deviceInfo``/``getWorkingTime`` transformResult.
                # `timeSystemWork` carries the device's total powered-on
                # time; subtracting `timeModeWorking` gives standby.
                v = stats.get("timeModeWorking")
                if isinstance(v, (int, float)):
                    try:
                        self._latest["working_seconds"] = int(v)
                    except (TypeError, ValueError):
                        pass
                tsw = stats.get("timeSystemWork")
                tmw = stats.get("timeModeWorking")
                if (
                    isinstance(tsw, (int, float))
                    and isinstance(tmw, (int, float))
                ):
                    try:
                        self._latest["standby_seconds"] = max(0, int(tsw) - int(tmw))
                    except (TypeError, ValueError):
                        pass
                online = stats.get("numOnlineWorking")
                offline = stats.get("numOfflineWorking")
                if (
                    isinstance(online, (int, float))
                    or isinstance(offline, (int, float))
                ):
                    try:
                        self._latest["session_count"] = (
                            int(online or 0) + int(offline or 0)
                        )
                    except (TypeError, ValueError):
                        pass
                # Legacy field names — kept as fallback for older
                # firmware revisions whose bundles pre-date the rename.
                for src, dst in (
                    ("workingTime",     "working_seconds"),
                    ("sessionCount",    "session_count"),
                    ("standbyTime",     "standby_seconds"),
                    ("toolRuntime",     "tool_runtime_seconds"),
                    ("totalWorkTime",   "working_seconds"),
                    ("totalStandbyTime", "standby_seconds"),
                    ("toolUseTime",     "tool_runtime_seconds"),
                    ("workCount",       "session_count"),
                ):
                    v = stats.get(src)
                    if isinstance(v, (int, float)):
                        self._latest[dst] = int(v)
            self._statistics_has_time = isinstance(stats, dict) and any(
                isinstance(stats.get(k), (int, float))
                for k in ("timeModeWorking", "workingTime", "totalWorkTime")
            )
            if not self._statistics_has_time:
                # Some firmware (F2 Ultra UV) has only counts in
                # statistics; its working time is machineInfo's
                # ``worktime``, as Studio shows it.
                try:
                    data = await self.request(self.PATH_DEVICE_INFO, "GET")
                except Exception:
                    data = None
                if isinstance(data, dict):
                    self._latch_worktime(data)

        # 5. Progress — only when a job is running.
        if state.status in (XtoolStatus.PROCESSING,
                             XtoolStatus.PROCESSING_READY,
                             XtoolStatus.FRAMING):
            try:
                prog = await self.request(self.PATH_PROGRESS, "GET")
            except Exception:
                prog = None
            if isinstance(prog, dict):
                # The P3 names the elapsed seconds ``time``
                wt = prog.get("workingTime") or prog.get("totalTime") or prog.get("time")
                if isinstance(wt, (int, float)):
                    state.task_time = int(wt)
                    # Newer than a task time a push cached (the last job's)
                    self._latest["task_time"] = int(wt)

        # 6. Alarms — alarm presence, slow cadence. Skip once cached as
        # unsupported (F1 / GS005 / HJ003 / M1Ultra / P2S / P3 / DT001
        # don't expose ``/v1/device/alarms`` — alarm transitions still
        # arrive via push frames `/temperature/alarm`, `/laser_head/alarm`
        # etc.).
        if (
            slow
            and self.PATH_ALARMS not in self._unsupported_endpoints
        ):
            try:
                alarms = await self.request(self.PATH_ALARMS, "GET")
            except RuntimeError as err:
                msg = str(err)
                if any(c in msg for c in ("code -2", "code -3", "code 10", "code 1:", "code 404")):
                    _LOGGER.debug(
                        "V2 %s rejected by firmware (%s) — caching as unsupported",
                        self.PATH_ALARMS, msg,
                    )
                    self._unsupported_endpoints.add(self.PATH_ALARMS)
                alarms = None
            except Exception:
                alarms = None
            if isinstance(alarms, dict):
                lst = alarms.get("alarms") or alarms.get("data") or []
                self._latest["alarm_present"] = bool(lst)
            elif isinstance(alarms, list):
                self._latest["alarm_present"] = bool(alarms)

        self._poll_counter = 0 if asleep else self._poll_counter + 1

        # 7. Push-cached values (overrule poll if newer)
        self._apply_latest_to_state(state)

        if self._assume_smoking_fan_off:
            self._assume_smoking_fan_off = False
            if model is not None and getattr(model, "has_smoking_fan", False):
                state.smoking_fan_running = False

        if self._assume_red_dot_on:
            self._assume_red_dot_on = False
            if (
                model is not None
                and getattr(model, "has_ir_led", False)
                and not self._red_dot_reported
            ):
                state.ir_led_global = True
                state.ir_led_close = True

        _LOGGER.debug(
            "V2 poll resolved: status=%s task_id=%r task_time=%s "
            "working_mode=%r cover_open=%s drawer_open=%s "
            "machine_lock=%s air_assist=%s "
            "position=(%s,%s,%s) gyro=(%s,%s,%s) water=(%s°C,%s) "
            "alarm=%s",
            state.status, state.task_id, state.task_time,
            state.working_mode, state.cover_open, state.drawer_open,
            state.machine_lock, state.air_assist_connected,
            state.position_x, state.position_y, state.position_z,
            state.gyro_x, state.gyro_y, state.gyro_z,
            state.water_temperature, state.water_flow,
            state.alarm_present,
        )

    def _apply_peripheral_param(
        self,
        ptype: str,
        p: dict[str, Any],
        state: XtoolDeviceState,
    ) -> None:
        """Translate a `/v1/peripheral/param?type=<X>` GET response into
        ``state`` field assignments. ``state`` field is the canonical
        target — ``_latest`` is bypassed because we're already inside
        the active poll cycle."""
        # F2 Ultra UV firmware (40.130.021.00.ht2) returns gap state as
        # ``{stateMCU, stateRK3562}`` — the cover sensor is read by both
        # the safety-MCU and the application processor. Fall back to the
        # MCU value when the unified ``state`` field is missing.
        st = p.get("state") or p.get("stateMCU") or p.get("stateRK3562")
        is_on = st == "on" if isinstance(st, str) else None
        is_off = st == "off" if isinstance(st, str) else None

        if ptype == "gap":
            state.cover_open = is_on
        elif ptype == "machine_lock":
            # USB safety-key presence (Studio's UsbKeyLockStatus).
            # state="on" = key inserted → True (plugged in).
            state.machine_lock = is_on
        elif ptype == "airassistV2":
            state.air_assist_connected = is_on
        elif ptype == "drawer":
            state.drawer_open = is_on
        elif ptype == "cooling_fan":
            state.cooling_fan_running = is_on
        elif ptype == "smoking_fan":
            if st in ("install", "uninstall"):
                state.smoking_fan_installed = st == "install"
                self._latest["smoking_fan_installed"] = (
                    state.smoking_fan_installed
                )
            else:
                state.smoking_fan_running = is_on
        elif ptype == "uv_fire_sensor":
            state.uv_fire_alarm = is_on
        elif ptype == "water_pump":
            state.water_pump_running = is_on
        elif ptype == "water_line":
            state.water_line_ok = is_on
        elif ptype == "water_tmp":
            v = p.get("temp") or p.get("value")
            if isinstance(v, (int, float)):
                state.water_temperature = float(v)
        elif ptype == "water_flow":
            v = p.get("flow") or p.get("value")
            if isinstance(v, (int, float)):
                state.water_flow = float(v)
        elif ptype == "gyro":
            for axis in ("x", "y", "z"):
                v = p.get(axis)
                if isinstance(v, (int, float)):
                    setattr(state, f"gyro_{axis}", float(v))
        elif ptype == "laser_head":
            for src, dst in (("x", "position_x"), ("y", "position_y"),
                             ("z", "position_z")):
                v = p.get(src)
                if isinstance(v, (int, float)):
                    setattr(state, dst, float(v))
        elif ptype == "ir_measure_distance":
            v = p.get("distance") or p.get("value")
            if isinstance(v, (int, float)):
                state.last_distance_mm = float(v)
        elif ptype == "digital_screen":
            v = p.get("brightness") or p.get("value")
            if isinstance(v, (int, float)):
                state.display_brightness = int(v)
        elif ptype == "fill_light":
            # F-family V2 firmware returns ``{back, front}``; legacy
            # single-channel models still return ``{brightness}``.
            front = p.get("front")
            back = p.get("back")
            if isinstance(front, (int, float)):
                state.fill_light_a = int(front)
            if isinstance(back, (int, float)):
                state.fill_light_b = int(back)
            if front is None and back is None:
                v = p.get("brightness") or p.get("value")
                if isinstance(v, (int, float)):
                    state.fill_light_a = int(v)
                    state.fill_light_b = int(v)
        elif ptype == "workhead_ID":
            head, multi = tool_heads.parse_workhead(p)
            if head is not None:
                state.workhead_id = head
                if head != tool_heads.MULTI_FUNCTION_CARRIAGE:
                    state.blade = None
            if multi is not None:
                state.basic_carriage = multi
        elif ptype == "knife_head":
            # Read before this poll's ``workhead_ID`` answered: the
            # carriage may have been swapped out meanwhile.
            module = tool_heads.parse_blade(p)
            if module is not None and state.workhead_id == tool_heads.MULTI_FUNCTION_CARRIAGE:
                state.blade = module
        elif ptype == "ext_purifier":
            v = p.get("speed") or p.get("value")
            if isinstance(v, (int, float)):
                state.purifier_speed = int(v)
                state.purifier_on = state.purifier_speed > 0
        elif ptype == "ir_led":
            # Single LED array on V2 hardware (see ``has_ir_led``
            # entity comment). Shape mirrors ``gap``: ``state="on"``
            # / ``"off"``. Mirror to both ``ir_led_global`` and
            # ``ir_led_close`` so future ``closeup`` index queries
            # don't desync.
            if is_on is True:
                state.ir_led_global = True
                state.ir_led_close = True
                self._red_dot_reported = True
            elif is_off is True:
                state.ir_led_global = False
                state.ir_led_close = False
                self._red_dot_reported = True
        else:
            _LOGGER.debug(
                "V2 peripheral/param type=%r returned shape we don't parse: "
                "%r — please report",
                ptype, p,
            )

    def _has_fill_light_bri(self) -> bool:
        return self._model is not None and self._model.has_fill_light_bri

    def _latch_fill_light_brightness(self, kv: dict[str, Any]) -> None:
        if self._has_fill_light_bri() and "fillLightBrightness" in kv:
            self._latest["fill_light_a"] = kv["fillLightBrightness"]

    async def set_fill_light_bri(self, value: int) -> None:
        """Set the one fill light as Studio's F1 Ultra bundles do.

        The config keeps the value; ``set_bri`` lights the LEDs (channel
        0, though the peripheral read reports the channel as 1).
        """
        await self.set_config("fillLightBrightness", value)
        await self.set_peripheral("fill_light", "set_bri", idx=0, value=value)

    def _apply_configs(self, cfg: dict[str, Any]) -> None:
        """Latch `/v1/device/configs` GET response keys into `_latest`.

        The response usually nests the key/value blob under
        ``cfg["data"]["kv"]`` or directly under ``cfg["kv"]``; tolerate
        both shapes plus a top-level dict for older firmware.
        """
        kv = cfg
        if isinstance(cfg.get("kv"), dict):
            kv = cfg["kv"]
        elif isinstance(cfg.get("data"), dict):
            inner = cfg["data"]
            kv = inner.get("kv") if isinstance(inner.get("kv"), dict) else inner
        if not isinstance(kv, dict):
            return
        _config_keys = (
            ("flameAlarm",          "flame_alarm_v2_enabled"),
            ("beepEnable",          "beep_enabled_v2"),
            ("gapCheck",            "gap_check_enabled"),
            ("machineLockCheck",    "machine_lock_check_enabled"),
            ("autoSleepEnable",     "auto_sleep_enable"),
            ("fillLightBrightFront","fill_light_a"),
            ("fillLightBrightBack", "fill_light_b"),
            # See DEVICE_CONFIG push fan-out above — ``purifierTimeout``
            # doubles as the F2 family exhaust-fan post-run timer.
            ("purifierTimeout",     "purifier_timeout"),
            ("purifierTimeout",     "smoking_fan_duration"),
            ("workingMode",         "working_mode"),
            ("airAssistDelay",      "air_assist_close_delay"),
            ("airassistCut",        "air_assist_gear_cut"),
            ("airassistGrave",      "air_assist_gear_grave"),
            ("sleepTimeout",        "sleep_timeout"),
            ("sleepTimeoutOpenGap", "sleep_timeout_open_gap"),
            ("printToolType",       "print_tool_type"),
            ("mdMode",              "md_mode_enabled"),
            # TODO v2.5.5 — entity scaffolding deferred:
            # ("gapCheckWithKey",            "gap_check_with_key"),
            # ("globalOffsetZ",              "global_offset_z"),
            # ("innerZOffset",               "inner_z_offset"),
            # ("secondOffsetFlag",           "second_offset_flag"),
            # ("zPositionCompensateSmall",   "z_position_compensate_small"),
        )
        for src, dst in _config_keys:
            if src in kv:
                self._latest[dst] = kv[src]
        self._latch_fill_light_brightness(kv)
        # ``workingMode`` enum → ``stops_when_moved`` bool mirror.
        # Polarity: ``NORMAL`` = stationary / enforcement on,
        # ``HANDLE`` = handheld override / enforcement off. The same as
        # the DEVICE_CONFIG push handler and the switch's own writes;
        # the poll used to read it inverted, so the switch flipped back
        # at the next config poll after every push.
        if "workingMode" in kv:
            wm = str(kv["workingMode"] or "").upper()
            self._latest["stops_when_moved"] = wm == "NORMAL"

        # Surface unknown keys at debug level so we can extend the map
        # when new firmware revisions add new persistent settings.
        known = {src for src, _ in _config_keys}
        unknown = sorted(k for k in kv.keys() if k not in known)
        if unknown:
            _LOGGER.debug(
                "V2 /v1/device/configs unknown keys (not yet wired): %s",
                ", ".join(unknown),
            )

    # ── firmware flash (V2 three-step) ─────────────────────────────────

    async def flash_firmware(
        self,
        files: list[FirmwareFile],
        blobs: list[bytes],
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Three-step V2 flash via instruction WS + file_stream WS."""
        if not files or not blobs:
            raise RuntimeError("V2 flash: empty file list")
        machine_type = getattr(self, "_pending_machine_type", "") or "MXF"

        # 1. handshake — ready
        try:
            await self.request(
                self.PATH_UPGRADE_MODE,
                "PUT",
                params={"mode": "ready"},
                data={"machine_type": machine_type},
                timeout=60,
            )
        except Exception as err:
            raise RuntimeError(f"V2 firmware handshake failed: {err}") from err
        if progress_cb is not None:
            progress_cb(0.05)

        # 2. push the blob over file_stream
        await self._upload_file_stream(
            blobs[0],
            file_type=2,
            file_name="package.img",
            progress_cb=lambda f: progress_cb(0.05 + f * 0.85)
            if progress_cb else None,
        )
        if progress_cb is not None:
            progress_cb(0.9)

        # 3. trigger the burn
        try:
            await self.request(
                self.PATH_UPGRADE_MODE,
                "PUT",
                params={"mode": "upgrade"},
                data={"force_upgrade": 1, "action": "burn", "atomm": 1},
                timeout=120,
            )
        except Exception as err:
            raise RuntimeError(f"V2 firmware trigger failed: {err}") from err
        if progress_cb is not None:
            progress_cb(1.0)

    async def _upload_file_stream(
        self,
        blob: bytes,
        file_type: int,
        file_name: str,
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Open the file_stream WS, push a binary blob, close.

        Best-effort framing: opens a fresh ``function=file_stream`` WS,
        sends a JSON descriptor first (``{"fileType":..,"fileName":..}``)
        then the raw bytes as a single BINARY frame. The exact
        chunk-size + ack handshake the real device expects is not
        documented; this mirrors how axios-over-WS schedules a
        ``isFileTransfer:true`` request.
        """
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        url = (
            f"wss://{self.host}:{self._port}{WSV2_PATH}"
            f"?id={_CLIENT_SESSION_ID}&function=file_stream"
        )
        async with self._session.ws_connect(
            url,
            ssl=_ssl_context(),
            timeout=aiohttp.ClientTimeout(total=WSV2_FILE_UPLOAD_TIMEOUT),
            heartbeat=None,
            max_msg_size=0,
        ) as ws:
            descriptor = {
                "fileType": file_type,
                "fileName": file_name,
                "fileSize": len(blob),
            }
            await ws.send_str(json.dumps(descriptor))
            # Stream the blob in 64 KiB chunks so the progress callback
            # ticks while the upload is in flight.
            chunk_size = 64 * 1024
            sent = 0
            while sent < len(blob):
                chunk = blob[sent:sent + chunk_size]
                await ws.send_bytes(chunk)
                sent += len(chunk)
                if progress_cb is not None and len(blob) > 0:
                    progress_cb(min(sent / len(blob), 1.0))
            # Closing JSON marker so the server knows the stream is done.
            await ws.send_str(json.dumps({"transferFinish": True}))
            try:
                ack = await asyncio.wait_for(ws.receive(), timeout=15)
                if ack.type == aiohttp.WSMsgType.TEXT:
                    _LOGGER.debug("V2 file_stream ack: %s", ack.data)
            except asyncio.TimeoutError:
                _LOGGER.debug("V2 file_stream: no ack received (timeout)")

    def _next_file_channel(self) -> int:
        """Pick a fresh channel ID for a file-transfer download."""
        self._file_channel_counter = (
            self._file_channel_counter + 1
        ) & WSV2_FILE_MAX_CHANNEL
        return self._file_channel_counter

    async def _download_file_stream(
        self,
        filename: str,
        file_type: int = 5,
        timeout: float = 30.0,
    ) -> bytes:
        """Download a file from the device via Studio's sliding-window protocol.

        Verified against Studio v1.7.23 ``main.e_TJj9fA.js``
        (``fileTransfer.buildFileTransfer`` +
        ``FileDownloader.startDownload/handleFileData``,
        constants in ``Iv/Lv/Rv/zv/Bv/Vv``). Flow:

        1. Reserve a single-byte channel ID (``Rv.MAX_CHANNEL = 255``).
        2. Send ``PUT /v1/filetransfer/download`` on the
           **instruction** channel via :meth:`request` with body
           ``{filetype, filename, digesttype:1 (MD5), channel,
           packetsize:<default>}``. Response payload is
           ``{filesize, digesttype, digestdata:<md5>, packetsize}``
           — firmware may return a smaller ``packetsize`` than we
           asked for; respect that.
        3. Open a fresh ``?function=file_stream`` WS.
        4. Send a binary ``FILE_REQUEST`` packet (10 bytes) on the
           file_stream WS, wrapped with envelope
           ``protocol_type=FILE_TRANSFER``:

                byte 0     : opcode = 1 (FILE_REQUEST)
                byte 1     : channel
                bytes 2-6  : offset (5-byte big-endian)
                bytes 7-9  : windowSize (3-byte big-endian,
                             ``min(Iv=5 MiB, filesize - offset)``)

        5. Firmware replies with ``FILE_DATA`` packets on the
           file_stream WS, each envelope-wrapped with
           ``protocol_type=FILE_TRANSFER``:

                byte 0     : opcode = 129 (FILE_DATA)
                byte 1     : channel
                bytes 2-6  : offset (5-byte big-endian)
                bytes 7+   : raw file bytes at ``offset``

        6. When ``receivedSize`` in the current window equals the
           requested window, send the next ``FILE_REQUEST`` with
           the new offset. Repeat until ``receivedSize == filesize``.
        7. Verify ``md5(buffer) == handshake.digestdata``. On
           mismatch, skip finish and return empty (Studio's
           ``FileDownloader.handleFileData`` throws here).
        8. Send ``PUT /v1/filetransfer/finish`` on the instruction
           channel with body
           ``{code:0, message:"file transfer finish", channel}``.
        """
        # ---- Step 1 — reserve channel ------------------------------
        channel = self._next_file_channel()

        # ---- Step 2 — instruction-channel handshake ---------------
        try:
            handshake = await self.request(
                "/v1/filetransfer/download",
                "PUT",
                data={
                    "filetype": file_type,
                    "filename": filename,
                    "digesttype": WSV2_FILE_DIGEST_MD5,
                    "channel": channel,
                    "packetsize": WSV2_FILE_DEFAULT_PACKET,
                },
                timeout=timeout,
            )
        except Exception as err:
            _LOGGER.debug(
                "V2 file_stream /v1/filetransfer/download handshake "
                "failed for %s: %s", filename, err,
            )
            return b""

        if not isinstance(handshake, dict):
            _LOGGER.debug(
                "V2 file_stream handshake reply not a dict: %r", handshake,
            )
            return b""
        try:
            filesize = int(handshake.get("filesize") or 0)
        except (TypeError, ValueError):
            filesize = 0
        if filesize <= 0:
            _LOGGER.debug(
                "V2 file_stream handshake missing/zero filesize: %r",
                handshake,
            )
            return b""
        digest = handshake.get("digestdata") or ""
        packetsize = handshake.get("packetsize")
        window_cap = WSV2_FILE_DEFAULT_WINDOW
        if isinstance(packetsize, int) and packetsize > 0:
            window_cap = min(window_cap, packetsize)
        _LOGGER.debug(
            "V2 file_stream handshake OK filename=%s channel=%d "
            "filesize=%d packetsize=%s digest=%s",
            filename, channel, filesize, packetsize, digest,
        )

        # ---- Step 3 — open file_stream WS -------------------------
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        url = (
            f"wss://{self.host}:{self._port}{WSV2_PATH}"
            f"?id={_CLIENT_SESSION_ID}&function=file_stream"
        )
        buffer = bytearray(filesize)
        received = 0
        window_requested = 0
        window_received = 0
        scan = bytearray()

        async with self._session.ws_connect(
            url,
            ssl=_ssl_context(),
            timeout=aiohttp.ClientTimeout(total=timeout),
            heartbeat=None,
            max_msg_size=0,
        ) as ws:

            def build_file_request(offset: int, size: int) -> bytes:
                packet = bytearray(WSV2_FILE_REQUEST_HEADER)
                packet[0] = WSV2_FILE_OP_REQUEST
                packet[1] = channel & 0xFF
                # 5-byte big-endian offset
                for i in range(5):
                    packet[2 + i] = (offset >> (8 * (4 - i))) & 0xFF
                # 3-byte big-endian window size
                for i in range(3):
                    packet[7 + i] = (size >> (8 * (2 - i))) & 0xFF
                # Studio calls sendCmd(..., calCrc16=false) for
                # FILE_REQUEST — bit 7 of the protocol_type byte
                # set, payload CRC zeroed. Match verbatim.
                return _encode_frame(
                    bytes(packet),
                    protocol_type=WSV2_PROTOCOL_FILE_TRANSFER,
                    cal_crc16=False,
                )

            async def request_window(offset: int) -> int:
                size = min(window_cap, filesize - offset)
                await ws.send_bytes(build_file_request(offset, size))
                _LOGGER.debug(
                    "V2 file_stream TX FILE_REQUEST channel=%d offset=%d "
                    "windowSize=%d",
                    channel, offset, size,
                )
                return size

            # ---- Step 4 — kick off first window --------------------
            window_requested = await request_window(0)
            deadline = time.monotonic() + timeout

            while received < filesize:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _LOGGER.debug(
                        "V2 file_stream download %s timed out after "
                        "%.1fs (received %d / %d bytes)",
                        filename, timeout, received, filesize,
                    )
                    break
                try:
                    msg = await asyncio.wait_for(
                        ws.receive(), timeout=remaining,
                    )
                except asyncio.TimeoutError:
                    break

                if msg.type == aiohttp.WSMsgType.BINARY:
                    scan.extend(msg.data)
                    frames, scan_rem = _decode_frames(bytes(scan))
                    scan = bytearray(scan_rem)
                    for protocol_type, payload in frames:
                        if protocol_type != WSV2_PROTOCOL_FILE_TRANSFER:
                            _LOGGER.debug(
                                "V2 file_stream unexpected "
                                "protocol_type=%d len=%d",
                                protocol_type, len(payload),
                            )
                            continue
                        if len(payload) == 1 and payload[0] == 0x82:
                            # Pong / keep-alive.
                            continue
                        if len(payload) < WSV2_FILE_DATA_HEADER:
                            _LOGGER.debug(
                                "V2 file_stream short FILE_DATA payload "
                                "len=%d — ignored", len(payload),
                            )
                            continue
                        opcode = payload[0]
                        if opcode != WSV2_FILE_OP_DATA:
                            _LOGGER.debug(
                                "V2 file_stream unexpected opcode=%d "
                                "on channel=%d", opcode, payload[1],
                            )
                            continue
                        pkt_channel = payload[1]
                        if pkt_channel != (channel & 0xFF):
                            _LOGGER.debug(
                                "V2 file_stream FILE_DATA channel "
                                "mismatch got=%d want=%d",
                                pkt_channel, channel,
                            )
                            continue
                        offset = int.from_bytes(payload[2:7], "big")
                        content = payload[WSV2_FILE_DATA_HEADER:]
                        if offset + len(content) > filesize:
                            _LOGGER.debug(
                                "V2 file_stream FILE_DATA overrun "
                                "offset=%d len=%d filesize=%d — truncated",
                                offset, len(content), filesize,
                            )
                            content = content[: filesize - offset]
                        buffer[offset : offset + len(content)] = content
                        received += len(content)
                        window_received += len(content)
                    if (
                        window_received >= window_requested
                        and received < filesize
                    ):
                        window_received = 0
                        window_requested = await request_window(received)
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    _LOGGER.debug(
                        "V2 file_stream unexpected TEXT frame: %s",
                        msg.data,
                    )
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSED,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.ERROR,
                ):
                    break

        if received < filesize:
            _LOGGER.debug(
                "V2 file_stream download %s incomplete — %d / %d bytes",
                filename, received, filesize,
            )
            return b""

        # ---- Step 5 — MD5 verify vs handshake digestdata -----------
        # Studio's ``FileDownloader.handleFileData`` verifies the
        # reassembled buffer against ``digestdata`` from the
        # handshake before sending ``filetransfer/finish``. On
        # mismatch Studio throws ``Error("File MD5 verification
        # failed")`` and skips ``finish`` entirely so firmware
        # doesn't mark the transfer complete on our end. Mirror
        # that: log expected/actual, skip finish, return empty.
        if digest:
            actual = hashlib.md5(buffer).hexdigest()
            if actual.lower() != str(digest).lower():
                _LOGGER.debug(
                    "V2 file_stream MD5 verification failed "
                    "expected=%s actual=%s filename=%s size=%d",
                    digest, actual, filename, received,
                )
                return b""

        # ---- Step 6 — best-effort finish --------------------------
        try:
            await self.request(
                "/v1/filetransfer/finish",
                "PUT",
                data={
                    "code": 0,
                    "message": "file transfer finish",
                    "channel": channel,
                },
                timeout=3.0,
            )
        except Exception:
            pass

        _LOGGER.debug(
            "V2 file_stream download %s finished — %d bytes (MD5 OK)",
            filename, received,
        )
        return bytes(buffer)

    def set_machine_type(self, machine_type: str) -> None:
        """Stash the model's firmware_machine_type for the next flash call."""
        self._pending_machine_type = machine_type

    # The REST-family hook is stubbed here so coordinators that share a
    # base coordinator class don't crash when calling it on a V2 device.
    def set_strategy(self, strategy: str) -> None:  # pragma: no cover
        self._pending_strategy = strategy

    def set_model(self, model) -> None:
        """Stash the resolved ``XtoolDeviceModel`` so ``poll_state``
        can gate per-model peripheral queries (water, gyro, drawer …).
        """
        self._pending_model = model
        self._model = model

    async def upload_accessory_firmware(
        self,
        accessory_type_id: str,
        blob: bytes,
        md5: str,
        filename: str,
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Not yet implemented on WS-V2 firmware.

        V2 uses a different upload shape than the REST/S1/D-series
        ``/upload`` + ``/v1/parts/firmware/upgrade`` path: the blob
        rides the ``file_stream`` WS channel with
        ``params={fileType:2, fileName:<md5>}`` and the trigger goes
        through ``parts_control`` against
        ``/v1/platform/accessories/upgrade`` with
        ``{params:{id:<numeric-Te-type-id>}, data:{filename:<md5>}}``.

        Needs:
        - ``Te`` numeric type-id lookup table (Te enum from
          PROTOCOL.md — already documented).
        - File-stream client wiring (the integration already has
          ``_ws_file`` initialised; needs a ``send_binary`` helper
          that emits the chunked-upload framing Studio uses).
        - Progress reporting via the ``accessory.upgradeProgressInfo``
          push frame on the instruction channel.

        Leaving as a clean ``NotImplementedError`` until a V2-firmware
        owner can validate the flow end-to-end.
        """
        raise NotImplementedError(
            "Accessory firmware updates over WS-V2 are not yet "
            "implemented — feature flag pending hardware-side "
            "validation. Track issue in the integration repo."
        )
