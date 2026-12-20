"""WebSocket M-code protocol for xTool S1 devices.

The S1 has two communication paths:
- WebSocket on port 8081: real-time push frames + request/response commands
- HTTP on port 8080: system queries, file upload, command fallback via POST /cmd

Push frames from the device (no request needed):
- M222 → work state changes
- M810 → job filename changes
- M340 → alarm state changes
- M313 → Z-probe readings
- M15  → fill light physical on/off state

The XCS desktop app can conflict with our WebSocket connection. When detected,
we switch to XCS Compatibility Mode (HTTP-only operation via POST /cmd).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import aiohttp

from ...const import XtoolStatus
from ..base import (
    DeviceInfo,
    FirmwareFile,
    LaserInfo,
    XtoolDeviceState,
    XtoolProtocol,
    parse_param_float,
    parse_param_int,
    parse_params,
    parse_quoted_string,
)


# --- S1 native M222 S-code → XtoolStatus map -------------------------------

_M222_STATUS_MAP: dict[int, XtoolStatus] = {
    0: XtoolStatus.INITIALIZING,
    1: XtoolStatus.IDLE,
    2: XtoolStatus.WIFI_SETUP,
    3: XtoolStatus.IDLE,
    4: XtoolStatus.ERROR_LIMIT,
    7: XtoolStatus.ERROR_LASER_MODULE,
    9: XtoolStatus.ERROR_LIMIT,
    10: XtoolStatus.MEASURING,
    11: XtoolStatus.FRAME_READY,
    12: XtoolStatus.FRAMING,
    13: XtoolStatus.PROCESSING_READY,
    14: XtoolStatus.PROCESSING,
    15: XtoolStatus.PAUSED,
    16: XtoolStatus.FIRMWARE_UPDATE,
    17: XtoolStatus.SLEEPING,
    18: XtoolStatus.CANCELLING,
    19: XtoolStatus.FINISHED,
    20: XtoolStatus.ERROR_LIMIT,
    21: XtoolStatus.ERROR_LASER_CONTROL,
    22: XtoolStatus.ERROR_LASER_MODULE,
    24: XtoolStatus.MEASURE_AREA,
}


# --- S1-owned ports ---------------------------------------------------------

S1_HTTP_PORT = 8080
S1_WS_PORT = 8081


# --- S1 M-code commands -----------------------------------------------------
# Common query commands (send as-is, device echoes back with parameters).

CMD_DEVICE_STATUS = "M222"
CMD_IP_ADDRESS = "M2002"
CMD_FULL_INFO = "M2003"
CMD_FILL_LIGHT = "M13"
CMD_FLAME_ALARM = "M340"
CMD_FIRE_LEVEL = "M343"
CMD_SMOKING_FAN = "M7"
CMD_AIR_ASSIST = "M15"
CMD_MOVE_STOP = "M318"
CMD_BEEPER = "M21"
CMD_AIR_ASSIST_DELAY = "M1099"
CMD_LASER_COORD = "M303"
CMD_TASK_ID = "M810"
CMD_TASK_TIME = "M815"
CMD_DEVICE_NAME = "M100"
CMD_POSITION = "M27"
CMD_XTOUCH_STATUS = "M362"
CMD_SD_CARD = "M321"
CMD_LIGHT_INTERFERENCE = "M2240"
CMD_Z_OFFSET = "M1113"
CMD_AIRFLOW_V2 = "M9009"
CMD_ACCESSORIES = "M1098"
CMD_LIFETIME_STATS = "M2008 A1"  # bare M2008 returns nothing — needs any param
CMD_LIGHT_ACTIVE = "M15"  # Also returns air assist status: A{enabled} S{gear}
# Z-probe / measure-mode M-codes (XCS startMeasure flow). Kept here for
# documentation; the integration does not currently expose a Z-probe entity
# because the on-device measure flow could not be reliably reproduced via
# either WebSocket or the HTTP /cmd endpoint.
CMD_PROBE_Z = "M313"               # XCS push frame "M313 X<f>Y<f>Z<f>" (Z value)
CMD_ZPROBE_TRIGGER = "M311 S0"     # XCS startMeasure
CMD_ZPROBE_RETRACT = "M311 R0"     # XCS resetFocusModel (only effective at xTouchResetPos)
CMD_ENTER_MEASURE_MODE = "M312 S1" # XCS enterMeasureMode prelude
CMD_EXIT_MEASURE_MODE = "M312 S0"  # XCS exitMeasureMode
CMD_GET_XTOUCH_RESET_POS = "M366"  # XCS deviceInfo position 5 → "X<n> Y<n>"
CMD_MOTION_INIT = "M110 X1 Y1 Z1"  # XCS prelude before raw G-code moves
# After-measure speeds (XCS afterMeasure: J2*60 = 900 mm/min, Xb = 12000 mm/min)
ZPROBE_Z_LIFT_SPEED = 900
ZPROBE_RESET_MOVE_SPEED = 12000
CMD_SERIAL_NUMBER = "M310"
CMD_FIRMWARE_VERSION = "M99"
CMD_LASER_INFO = "M116"
CMD_RISER_BASE = "M54"
CMD_WORKSPACE_DIMS = "M223"  # response: "M223 X<mm> Y<mm> Z<mm>"
CMD_DONGLE_CONNECTED = "M9098"  # Dongle: list connected BLE accessories
CMD_FULL_STATE_PUSH = "M2211"  # triggers full-state push frames (cheaper than M2003)
CMD_AIRFLOW_PURIFIER = "M9039"  # AP2 air cleaner state (push frame + query trigger)
AP2_POLL_INTERVAL = 30  # seconds between explicit M9039 queries when AP2 is enabled

# Job control / homing
CMD_PAUSE_JOB = "M22 S1"
CMD_RESUME_JOB = "M22 S0"
# Upgrade-mode M-code — kept as a documentation constant, not on the
# happy path. Studio v1.6.8 sniff + Studio v1.7.23 `enterUpgradeMode`
# bundle definition confirm this M-code is only issued as a recovery
# step by `handleUploadError`, never as a pre-upload trigger. The
# actual pre-upload check Studio sends is ``M322 <model_id>`` (see
# ``CMD_CAN_WRITE_DATA_PREFIX`` below).
CMD_ENTER_UPGRADE_MODE = "M22 S3"

# Pre-upload firmware-write permission query. Studio's `canWriteData`
# route: ``M322`` with the device model_id ("S1") as the sole
# argument. Response ``R1`` = write blocked; anything else = OK to
# proceed. Studio silently ignores a timeout on this query and moves
# straight to the upload — we mirror that: the query is best-effort.
CMD_CAN_WRITE_DATA_PREFIX = "M322"

# Per-board firmware filenames matching XCS / xTool Studio params.filename.
# The S1 firmware routes based on this path during the /upload step.
S1_FLASH_FILENAMES = {
    "xTool-d2-0x20": "update/motion_firmware/mcu_firmware.bin",
    "xTool-d2-0x21": "update/laser_firmware/mcu_firmware.bin",
    # xTool Studio uses `network_firmware`; XCS Android used `wifi_firmware`.
    # Newer firmware accepts the network_firmware path — switch to it.
    "xTool-d2-0x22": "update/network_firmware/mcu_firmware.bin",
}
CMD_CANCEL_JOB = "M108"
CMD_HOME_ALL = "M111 S7"
CMD_HOME_XY = "M111 S3"
CMD_HOME_Z = "M111 S2"

# HTTP system actions (GET /system?action=…)
HTTP_ACTION_VERSION = "version"
HTTP_ACTION_SOCKET_CONN = "socket_conn_num"
HTTP_ACTION_UPGRADE_PROGRESS = "get_upgrade_progress"

# XCS Compatibility Mode (S1-only)
XCS_KICK_LIMIT = 3  # disconnects within window to trigger XCS mode
XCS_KICK_WINDOW = 30.0  # seconds
XCS_RECOVERY_INTERVAL = 60.0
XCS_KICK_DETECTION_SECONDS = 10.0
STATS_POLL_INTERVAL = 300  # seconds between M2008 polls (5 minutes)
DONGLE_POLL_INTERVAL = 60  # seconds between M9098 (BLE accessories) polls

# M2003 JSON response keys
INFO_KEY_SERIAL_NUMBER = "M310"
INFO_KEY_DEVICE_NAME = "M100"
INFO_KEY_POWER_INFO = "M116"
INFO_KEY_MAIN_FIRMWARE = "M99"
INFO_KEY_LASER_FIRMWARE = "M1199"
INFO_KEY_WIFI_FIRMWARE = "M2099"
INFO_KEY_ACCESSORIES = "M1098"
INFO_KEY_FILL_LIGHT = "M13"
INFO_KEY_STATUS = "M222"
INFO_KEY_POSITION = "M27"

# M1098 accessories array positions
ACCESSORY_IDX_PURIFIER = 0
ACCESSORY_IDX_FIRE_EXTINGUISHER = 1
ACCESSORY_IDX_AIR_PUMP_V1 = 2
ACCESSORY_IDX_AIR_PUMP_V2 = 3
ACCESSORY_IDX_FIRE_EXTINGUISHER_V15 = 4

ACCESSORY_NAMES: dict[int, str] = {
    ACCESSORY_IDX_PURIFIER: "Purifier",
    ACCESSORY_IDX_FIRE_EXTINGUISHER: "Fire Extinguisher",
    ACCESSORY_IDX_AIR_PUMP_V1: "Air Pump 1.0",
    ACCESSORY_IDX_AIR_PUMP_V2: "Air Pump 2.0",
    ACCESSORY_IDX_FIRE_EXTINGUISHER_V15: "Fire Extinguisher v1.5",
}

# M54 riser-base codes
RISER_BASE_NAMES: dict[int, str] = {
    1: "Riser base",
    2: "Heightening kit",
}

# Laser module info parsed from M116 (X{type}Y{watts}B{producer}P{process}L{tube})
LASER_TYPE_NAMES: dict[int, str] = {
    0: "Diode",
    1: "Infrared",
}
LASER_POWERS_IR = {2, 3}


def get_laser_type_name(laser_type: int, power_watts: int) -> str:
    """Return the human-readable laser type."""
    if power_watts in LASER_POWERS_IR:
        return "Infrared"
    if power_watts > 0:
        return "Diode"
    return LASER_TYPE_NAMES.get(laser_type, "Unknown")


# --- S1-specific parsers (M2003 JSON, M116, M223, M1098) --------------------


def parse_laser_info(raw: str) -> LaserInfo:
    """Parse the M116 power-info string into LaserInfo."""
    laser = LaserInfo()
    if not raw:
        return laser
    params = parse_params(raw)
    for key, attr in (
        ("X", "laser_type"),
        ("Y", "power_watts"),
        ("B", "laser_producer"),
        ("P", "process_type"),
        ("L", "laser_tube"),
    ):
        try:
            setattr(laser, attr, int(params.get(key, "0")))
        except ValueError:
            pass
    return laser


def parse_m2003(raw: str) -> DeviceInfo:
    """Parse the M2003 JSON dump into a structured DeviceInfo.

    S1 firmware sometimes embeds raw ASCII control characters
    (``\\x15`` NAK, etc.) inside the ``M1098`` accessory-slot array
    when a slot's stale entry has corrupted/stub bytes. Strict
    JSON rejects unescaped control chars in strings, which would
    leak through as a full parse failure and leave the coordinator
    permanently stuck on whatever ``firmware_version`` /
    ``serial_number`` the config entry initially held.

    Strip the offending bytes before handing the payload to
    ``json.loads``. ``parse_accessories`` does its own
    control-char filtering on the M1098 slot strings later, so we
    can drop them here without losing any slot semantics.
    """
    info = DeviceInfo()
    json_str = raw.replace(CMD_FULL_INFO, "", 1).strip()
    if not json_str:
        return info
    # Drop ASCII control characters (< 0x20) other than tab / LF /
    # CR — those are valid JSON whitespace.
    sanitised = "".join(
        c for c in json_str if ord(c) >= 0x20 or c in ("\t", "\n", "\r")
    )
    try:
        data = json.loads(sanitised)
    except json.JSONDecodeError:
        return info

    info.serial_number = data.get(INFO_KEY_SERIAL_NUMBER, "")
    info.device_name = data.get(INFO_KEY_DEVICE_NAME, "")
    info.main_firmware = data.get(INFO_KEY_MAIN_FIRMWARE, "")
    info.laser_firmware = data.get(INFO_KEY_LASER_FIRMWARE, "")
    info.wifi_firmware = data.get(INFO_KEY_WIFI_FIRMWARE, "")
    info.laser = parse_laser_info(data.get(INFO_KEY_POWER_INFO, ""))
    return info


def parse_workspace_dims(raw: str) -> tuple[float, float, float]:
    """Parse 'M223 X… Y… Z…' into (x, y, z) mm tuple."""
    return (
        parse_param_float(raw, "X"),
        parse_param_float(raw, "Y"),
        parse_param_float(raw, "Z"),
    )


def parse_accessories(raw: str) -> list[str]:
    """Parse the M1098 quoted-string array into a list of firmware versions.

    S1 firmware sometimes reports stub bytes (single control character
    like ``\\x15`` or a ``V40.x.y\\x15<garbage>`` prefix) for slots that
    are empty / detected-but-unplugged. Any entry containing an ASCII
    control character (< 0x20, excluding nothing — versions are pure
    printable text) is treated as empty so the slot doesn't materialise
    as a phantom child device.
    """
    content = raw.replace(CMD_ACCESSORIES, "", 1).strip()
    if not content:
        return []
    out: list[str] = []
    for part in content.split(","):
        v = part.strip().strip('"')
        if v and any(ord(c) < 0x20 for c in v):
            v = ""
        out.append(v)
    return out

_LOGGER = logging.getLogger(__name__)

# M9039 (AP2 air cleaner) format:
#   M9039 [A|C]<speed> ... H<%> I<%> J<%> K<%> L<%> ... D<n> S<n>
# Where A1-A4 = running with speed n, A0 = off, C-1 = auto, C0/Cn = auto idle/running.
# H/I/J/K/L are filter life percentages (pre / medium / activated carbon / dense carbon / hepa).
_M9039_SPEED_RE = re.compile(r"(?:^|\s)([AC])(-?\d+)")
_M9039_FILTERS_RE = re.compile(
    r"H(\d+).*?I(\d+).*?J(\d+).*?K(\d+).*?L(\d+)"
)
_M9039_D_RE = re.compile(r"(?:^|\s)D(\d+)")
_M9039_S_RE = re.compile(r"(?:^|\s)S(\d+)")

_AP2_F0F7_HEADER = bytes([0x45, 0x73, 0x60, 0x01, 0x00])


def _encode_ap2_frame(command: str) -> bytes:
    """Wrap an M9039 command in the S1's F0F7 binary WebSocket frame."""
    payload = (command.rstrip("\n") + "\n").encode("ascii")
    body = _AP2_F0F7_HEADER + payload
    checksum = sum(body) & 0x7F
    return bytes([0xF0]) + body + bytes([checksum, 0xF7])


def _decode_ap2_frame(data: bytes) -> str | None:
    """Unwrap an F0F7 binary WebSocket frame into its ASCII M-code payload."""
    if len(data) > 8 and data[0] == 0xF0 and data[-1] == 0xF7:
        return data[6:-2].decode("ascii", errors="ignore").strip()
    return None


def _parse_m9039(body: str) -> dict[str, Any]:
    """Parse M9039 payload into AP2 state dict."""
    out: dict[str, Any] = {}
    speed_match = _M9039_SPEED_RE.search(body)
    if speed_match:
        prefix, num = speed_match.group(1), int(speed_match.group(2))
        out["purifier_speed"] = 0 if (prefix == "C" and num <= 0) else num
        out["purifier_on"] = (prefix == "A" and num > 0) or (prefix == "C" and num > 0)
    filters = _M9039_FILTERS_RE.search(body)
    if filters:
        out["filter_pre"] = int(filters.group(1))
        out["filter_medium"] = int(filters.group(2))
        out["filter_carbon"] = int(filters.group(3))
        out["filter_dense_carbon"] = int(filters.group(4))
        out["filter_hepa"] = int(filters.group(5))
    d_match = _M9039_D_RE.search(body)
    if d_match:
        out["purifier_sensor_d"] = int(d_match.group(1))
    s_match = _M9039_S_RE.search(body)
    if s_match:
        out["purifier_sensor_s"] = int(s_match.group(1))
    return out


class S1Protocol(XtoolProtocol):
    """WebSocket M-code protocol used by xTool S1.

    Supports push-based state updates and XCS Compatibility Mode.
    """

    def __init__(self, host: str, ws_port: int = S1_WS_PORT, http_port: int = S1_HTTP_PORT) -> None:
        """Initialize the protocol."""
        super().__init__(host)
        self._ws_port = ws_port
        self._http_port = http_port
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._lock = asyncio.Lock()

        # Push state cache (updated by background listener)
        self._push_state: dict[str, str] = {}

        # XCS Compatibility Mode tracking
        self._xcs_mode = False
        self._kick_times: list[float] = []
        self._ws_connect_time: float = 0.0
        self._last_xcs_recovery_attempt: float = 0.0

        # Rotating command order: failed commands get priority next cycle
        self._failed_cmds: list[str] = []

        # Configurable poll intervals (seconds). Coordinator overrides these
        # via set_poll_intervals based on the user's options.
        self._stats_interval: int = STATS_POLL_INTERVAL
        self._dongle_interval: int = DONGLE_POLL_INTERVAL
        self._ap2_interval: int = AP2_POLL_INTERVAL

        # Lifetime stats slow poll
        self._last_stats_poll: float = -float(self._stats_interval)
        self._last_dongle_poll: float = -float(self._dongle_interval)

        # AP2 air-cleaner state (parsed from M9039 push frames + the
        # base coordinator's M9098 / per-accessory info polls). Always
        # tracked — there is no manual toggle anymore; if the AP2 isn't
        # paired the M9039 push simply never lands.
        self._ap2_state: dict[str, Any] = {}
        self._last_ap2_poll: float = -float(self._ap2_interval)

    def set_poll_intervals(
        self,
        stats: int | None = None,
        dongle: int | None = None,
    ) -> None:
        """Override per-poll cadences from the user's options."""
        if stats is not None:
            self._stats_interval = max(int(stats), 1)
        if dongle is not None:
            self._dongle_interval = max(int(dongle), 1)

    @property
    def connected(self) -> bool:
        """Return True if the WebSocket is connected."""
        return self._ws is not None and not self._ws.closed

    @property
    def xcs_compatibility_mode(self) -> bool:
        """Return True if in XCS Compatibility Mode."""
        return self._xcs_mode

    @property
    def recently_kicked(self) -> bool:
        """Return True if we were kicked recently (even before full XCS mode)."""
        if not self._kick_times:
            return False
        return time.monotonic() - self._kick_times[-1] < XCS_KICK_WINDOW

    async def connect(self) -> None:
        """Establish WebSocket connection."""
        if self.connected:
            return
        self._session = aiohttp.ClientSession()
        url = f"ws://{self.host}:{self._ws_port}/"
        try:
            self._ws = await self._session.ws_connect(url, timeout=10)
            self._ws_connect_time = time.monotonic()
            _LOGGER.debug("WebSocket connected to %s", url)
        except Exception:
            await self._close_session()
            raise

        # Kick a full-state push so all entities refresh quickly
        # without paying for an M2003 round-trip.
        try:
            await self._ws.send_str(CMD_FULL_STATE_PUSH + "\n")
        except Exception as err:
            _LOGGER.debug("M2211 trigger failed: %s", err)

    async def disconnect(self) -> None:
        """Close WebSocket connection."""
        if self._ws and not self._ws.closed:
            await self._ws.close()
        self._ws = None
        await self._close_session()

    async def _close_session(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    def _track_kick(self) -> None:
        """Track a WebSocket kick by the remote end.

        If enough kicks accumulate within the window, enter XCS Compatibility Mode.
        """
        session_duration = time.monotonic() - self._ws_connect_time
        if self._ws_connect_time == 0:
            return

        now = time.monotonic()
        self._kick_times.append(now)
        self._kick_times = [t for t in self._kick_times if now - t < XCS_KICK_WINDOW]

        if session_duration < XCS_KICK_DETECTION_SECONDS:
            _LOGGER.debug(
                "WebSocket kicked after %.1fs (%d kicks in window)",
                session_duration,
                len(self._kick_times),
            )

        if len(self._kick_times) >= XCS_KICK_LIMIT and not self._xcs_mode:
            _LOGGER.warning(
                "Detected %d quick disconnects — entering XCS Compatibility Mode. "
                "The XCS desktop app is likely open.",
                len(self._kick_times),
            )
            self._xcs_mode = True

    async def send_command(self, command: str, timeout: float = 5.0) -> str:
        """Send a G-code command and return the matching response.

        In XCS Compatibility Mode, commands go via HTTP POST /cmd.
        If WS fails, automatically falls back to HTTP.
        """
        if self._xcs_mode:
            return await self._send_command_http(command, timeout)

        result = await self._send_command_ws(command, timeout)
        if result:
            return result

        # WS failed — if we just entered XCS mode, retry via HTTP
        if self._xcs_mode:
            return await self._send_command_http(command, timeout)

        # WS failed but not in XCS mode yet — try HTTP fallback once
        if self.recently_kicked:
            return await self._send_command_http(command, timeout)

        return ""

    async def _send_command_ws(self, command: str, timeout: float = 5.0) -> str:
        """Send command via WebSocket."""
        async with self._lock:
            if not self.connected:
                try:
                    await self.connect()
                except Exception:
                    return ""
            assert self._ws is not None

            cmd_prefix = command.split()[0]

            try:
                if cmd_prefix == CMD_AIRFLOW_PURIFIER:
                    await self._ws.send_bytes(_encode_ap2_frame(command))
                else:
                    await self._ws.send_str(command + "\n")
            except Exception:
                self._track_kick()
                await self.disconnect()
                return ""

            loop = asyncio.get_event_loop()
            deadline = loop.time() + timeout
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return ""
                try:
                    msg = await asyncio.wait_for(
                        self._ws.receive(), timeout=remaining
                    )
                except asyncio.TimeoutError:
                    return ""
                if msg.type in (
                    aiohttp.WSMsgType.CLOSED,
                    aiohttp.WSMsgType.ERROR,
                    aiohttp.WSMsgType.CLOSING,
                ):
                    self._track_kick()
                    await self.disconnect()
                    return ""
                if msg.type == aiohttp.WSMsgType.TEXT:
                    response = msg.data.strip()
                    if response.startswith(cmd_prefix):
                        _LOGGER.debug("WS %s -> %s", command, response)
                        return response
                    self._handle_push_frame(response)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    response = _decode_ap2_frame(msg.data)
                    if response:
                        if response.startswith(cmd_prefix):
                            _LOGGER.debug("WS BIN %s -> %s", command, response)
                            return response
                        self._handle_push_frame(response)

    async def _send_command_http(self, command: str, timeout: float = 5.0) -> str:
        """Send a command via HTTP POST /cmd fallback.

        NOTE: /cmd is fire-and-forget — the device always returns
        '{"result":"ok"}' regardless of what the M-code does. Actual
        responses (state values) come back via WebSocket push frames.
        Only use this path for write/control commands during XCS
        Compatibility Mode, never for queries.
        """
        url = f"http://{self.host}:{self._http_port}/cmd"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    url,
                    data=command + "\n",
                    timeout=aiohttp.ClientTimeout(total=timeout),
                    headers={"Content-Type": "text/plain"},
                ) as resp:
                    if resp.status == 200:
                        result = (await resp.text()).strip()
                        _LOGGER.debug("HTTP %s -> %s", command, result)
                        return result
        except Exception as err:
            _LOGGER.debug("HTTP command %s failed: %s", command, err)
        return ""

    def _handle_push_frame(self, text: str) -> None:
        """Process a push frame and cache the value."""
        if " " not in text:
            return
        head, _, tail = text.partition(" ")
        if head in (
            CMD_DEVICE_STATUS,
            CMD_TASK_ID,
            CMD_FLAME_ALARM,
            CMD_LIGHT_ACTIVE,
            CMD_ACCESSORIES,
        ):
            self._push_state[head] = tail.strip()
        elif head == CMD_AIRFLOW_PURIFIER:
            parsed = _parse_m9039(tail.strip())
            if parsed:
                self._ap2_state.update(parsed)
        else:
            _LOGGER.debug("S1 unhandled push frame: %r", text)

    async def get_version(self) -> str | None:
        """Get firmware version via HTTP."""
        return await self._http_get(f"/system?action={HTTP_ACTION_VERSION}")

    async def get_device_info(self) -> DeviceInfo:
        """Get full device info via M2003 + M223 (workspace dimensions)."""
        info_raw = await self.send_command(CMD_FULL_INFO, timeout=5)
        info = parse_m2003(info_raw)
        name_raw = await self.send_command(CMD_DEVICE_NAME, timeout=5)
        name = parse_quoted_string(name_raw)
        if name:
            info.device_name = name
        # Workspace dims (static; queried once on first connect)
        try:
            dims_raw = await self.send_command(CMD_WORKSPACE_DIMS, timeout=3)
            if dims_raw:
                info.workspace_x, info.workspace_y, info.workspace_z = (
                    parse_workspace_dims(dims_raw)
                )
        except Exception as err:
            _LOGGER.debug("M223 workspace query failed: %s", err)
        return info

    async def get_connection_count(self) -> int:
        """Active client count via /system?action=socket_conn_num.

        Used by the S1 diagnostic sensor to display how many WS clients are
        currently connected (HA + XCS app + …).
        """
        result = await self._http_get(f"/system?action={HTTP_ACTION_SOCKET_CONN}")
        if result:
            try:
                return int(result)
            except ValueError:
                pass
        return 0

    async def check_http_heartbeat(self) -> bool:
        """Check if device is reachable via HTTP."""
        result = await self._http_get(f"/system?action={HTTP_ACTION_VERSION}")
        return result is not None

    async def try_xcs_recovery(self) -> bool:
        """Attempt to recover from XCS Compatibility Mode.

        Connects WS, sends a test command, waits, sends another.
        Only exits XCS mode if both succeed without getting kicked.
        """
        now = time.monotonic()
        if now - self._last_xcs_recovery_attempt < XCS_RECOVERY_INTERVAL:
            return False
        self._last_xcs_recovery_attempt = now

        try:
            await self.connect()
            # Send a test command and verify we get the right response
            result1 = await self._send_command_ws(CMD_DEVICE_STATUS, timeout=3)
            if not result1 or not self.connected:
                await self.disconnect()
                return False
            # Wait and test again to make sure we're not about to be kicked
            await asyncio.sleep(3)
            result2 = await self._send_command_ws(CMD_DEVICE_STATUS, timeout=3)
            if not result2 or not self.connected:
                await self.disconnect()
                return False
            _LOGGER.info("XCS Compatibility Mode recovery — switching back to normal WebSocket")
            self._xcs_mode = False
            self._kick_times.clear()
            return True
        except Exception:
            pass
        await self.disconnect()
        return False

    async def _http_get(self, path: str, timeout: float = 5.0) -> str | None:
        """Perform an HTTP GET request."""
        url = f"http://{self.host}:{self._http_port}{path}"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                    if resp.status == 200:
                        return (await resp.text()).strip()
        except Exception:
            pass
        return None

    async def poll_state(self, state: XtoolDeviceState) -> None:
        """Poll device state with rotating command order.

        Commands that failed in the previous cycle are sent first, ensuring
        all entities get updated over time even when the XCS app is causing
        intermittent WebSocket disconnects.

        Only successfully queried values are written to state — failed commands
        leave the previous value intact.
        """
        if self._xcs_mode:
            if not await self.check_http_heartbeat():
                raise ConnectionError("Device unreachable in XCS Compatibility Mode")
            await self.try_xcs_recovery()

        # Build command order: previously-failed commands first
        all_cmds = [
            CMD_DEVICE_STATUS, CMD_FILL_LIGHT, CMD_FLAME_ALARM, CMD_FIRE_LEVEL,
            CMD_SMOKING_FAN, CMD_BEEPER, CMD_MOVE_STOP, CMD_AIR_ASSIST_DELAY,
            CMD_LIGHT_ACTIVE, CMD_POSITION, CMD_TASK_ID, CMD_TASK_TIME,
            CMD_SD_CARD, CMD_ACCESSORIES, CMD_RISER_BASE,
        ]
        priority = [c for c in self._failed_cmds if c in all_cmds]
        rest = [c for c in all_cmds if c not in priority]
        ordered = priority + rest

        # Send queries and track failures
        responses: dict[str, str] = {}
        failed: list[str] = []
        for cmd in ordered:
            result = await self.send_command(cmd)
            responses[cmd] = result
            if not result:
                failed.append(cmd)
        self._failed_cmds = failed

        success_count = len(all_cmds) - len(failed)
        _LOGGER.debug(
            "Poll: %d/%d commands succeeded (failed: %s)",
            success_count, len(all_cmds),
            ", ".join(failed) if failed else "none",
        )

        # If ALL commands failed, this is a total connection loss
        if success_count == 0:
            raise ConnectionError("All commands failed — device unreachable")

        # Parse only successful responses — leave state fields unchanged for failures
        r = responses  # shorthand

        # Status (with push cache fallback)
        raw_status: int | None = None
        if r[CMD_DEVICE_STATUS]:
            raw_status = parse_param_int(r[CMD_DEVICE_STATUS], "S", -1)
        elif CMD_DEVICE_STATUS in self._push_state:
            raw_status = parse_param_int(
                f"{CMD_DEVICE_STATUS} {self._push_state[CMD_DEVICE_STATUS]}", "S", -1
            )
        if raw_status is not None and raw_status in _M222_STATUS_MAP:
            state.status = _M222_STATUS_MAP[raw_status]
        elif raw_status is not None and raw_status >= 0:
            _LOGGER.debug(
                "S1 M222 returned unknown status code S%s — please report",
                raw_status,
            )

        if r[CMD_FILL_LIGHT]:
            state.fill_light_a = parse_param_int(r[CMD_FILL_LIGHT], "A")
            state.fill_light_b = parse_param_int(r[CMD_FILL_LIGHT], "B")

        # Flame alarm (with push cache fallback)
        if r[CMD_FLAME_ALARM]:
            state.flame_alarm = parse_param_int(r[CMD_FLAME_ALARM], "A")
        elif CMD_FLAME_ALARM in self._push_state:
            state.flame_alarm = parse_param_int(f"{CMD_FLAME_ALARM} {self._push_state[CMD_FLAME_ALARM]}", "A")

        if r[CMD_FIRE_LEVEL]:
            state.fire_level = parse_param_int(r[CMD_FIRE_LEVEL], "S")

        if r[CMD_SMOKING_FAN]:
            state.smoking_fan_on = parse_param_int(r[CMD_SMOKING_FAN], "N") != 0
            state.smoking_fan_duration = parse_param_int(r[CMD_SMOKING_FAN], "D", 120)

        if r[CMD_BEEPER]:
            state.beeper_enabled = parse_param_int(r[CMD_BEEPER], "S") == 1

        if r[CMD_MOVE_STOP]:
            state.move_stop_enabled = parse_param_int(r[CMD_MOVE_STOP], "N") == 1

        if r[CMD_AIR_ASSIST_DELAY]:
            state.air_assist_close_delay = parse_param_int(r[CMD_AIR_ASSIST_DELAY], "T", 10)

        if r[CMD_POSITION]:
            state.position_x = parse_param_float(r[CMD_POSITION], "X")
            state.position_y = parse_param_float(r[CMD_POSITION], "Y")
            state.position_z = parse_param_float(r[CMD_POSITION], "Z")

        # Task ID (with push cache fallback). M810 returns "NULL" while
        # no job is loaded — keep the previous value in that case so
        # the sensor still surfaces the most recent job ID rather than
        # going Unknown between runs (matches the WS-V2 behaviour).
        if r[CMD_TASK_ID]:
            task_id = parse_quoted_string(r[CMD_TASK_ID]) or ""
            if task_id and task_id != "NULL":
                state.task_id = task_id
        elif CMD_TASK_ID in self._push_state:
            task_id = parse_quoted_string(f'{CMD_TASK_ID} {self._push_state[CMD_TASK_ID]}') or ""
            if task_id and task_id != "NULL":
                state.task_id = task_id

        if r[CMD_TASK_TIME]:
            # M815 keeps incrementing on the device even when no job is
            # active (it appears to track wall-clock seconds since the
            # last process started). Only surface the value while the
            # device is actually working — otherwise pin to 0 so the
            # sensor doesn't drift forever.
            active_states = {
                XtoolStatus.PROCESSING,
                XtoolStatus.PROCESSING_READY,
                XtoolStatus.PAUSED,
                XtoolStatus.FRAMING,
                XtoolStatus.FRAME_READY,
                XtoolStatus.MEASURING,
                XtoolStatus.MEASURE_AREA,
                XtoolStatus.WORKING_API,
                XtoolStatus.WORKING_BUTTON,
            }
            if state.status in active_states:
                state.task_time = parse_param_int(r[CMD_TASK_TIME], "T")
            else:
                state.task_time = 0

        if r[CMD_SD_CARD]:
            state.sd_card_present = parse_param_int(r[CMD_SD_CARD], "S") != 0

        if r[CMD_ACCESSORIES]:
            state.accessories_raw = parse_accessories(r[CMD_ACCESSORIES])

        if r[CMD_RISER_BASE]:
            state.riser_base = parse_param_int(r[CMD_RISER_BASE], "T")

        # M15 dual purpose: air assist status (A/S values) + light active (push frames)
        if r[CMD_LIGHT_ACTIVE]:
            state.air_assist_enabled = parse_param_int(r[CMD_LIGHT_ACTIVE], "A") == 1
            state.air_assist_level = parse_param_int(r[CMD_LIGHT_ACTIVE], "S")

        # Light active: use push frame if available, otherwise infer from brightness
        if CMD_LIGHT_ACTIVE in self._push_state:
            state.light_active = parse_param_int(
                f"M15 {self._push_state[CMD_LIGHT_ACTIVE]}", "S"
            ) != 0
        else:
            state.light_active = state.fill_light_a > 0 or state.fill_light_b > 0

        # Push-driven AP2 air-cleaner state (parsed by _handle_push_frame)
        if self._ap2_state:
            for key, value in self._ap2_state.items():
                setattr(state, key, value)

        # Periodically request M9039 to refresh AP2 state. Always
        # polled; if the AP2 isn't paired the firmware silently
        # returns nothing and ``_ap2_state`` stays empty.
        now2 = time.monotonic()
        if now2 - self._last_ap2_poll >= self._ap2_interval:
            self._last_ap2_poll = now2
            try:
                raw = await self.send_command(CMD_AIRFLOW_PURIFIER, timeout=4)
                if raw and raw.startswith(CMD_AIRFLOW_PURIFIER):
                    body = raw[len(CMD_AIRFLOW_PURIFIER):].strip()
                    parsed = _parse_m9039(body)
                    if parsed:
                        self._ap2_state.update(parsed)
                        for key, value in parsed.items():
                            setattr(state, key, value)
            except Exception as err:
                _LOGGER.debug("M9039 poll failed: %s", err)

        # Generic alarm flag (M340 != A0)
        if CMD_FLAME_ALARM in self._push_state:
            alarm_value = self._push_state[CMD_FLAME_ALARM]
            state.alarm_present = alarm_value not in ("A0", "0")

        # Slow poll: lifetime statistics (every 5 minutes)
        now = time.monotonic()
        if now - self._last_stats_poll >= self._stats_interval:
            self._last_stats_poll = now
            try:
                stats_raw = await self.send_command(CMD_LIFETIME_STATS, timeout=8)
                if stats_raw:
                    state.working_seconds = parse_param_int(stats_raw, "A")
                    state.session_count = parse_param_int(stats_raw, "B")
                    state.standby_seconds = parse_param_int(stats_raw, "C")
                    state.tool_runtime_seconds = parse_param_int(stats_raw, "D")
            except Exception as err:
                _LOGGER.debug("M2008 poll failed: %s", err)

        # Periodic poll: Bluetooth dongle connected accessories (M9098)
        if now - self._last_dongle_poll >= self._dongle_interval:
            self._last_dongle_poll = now
            try:
                raw = await self.send_command(CMD_DONGLE_CONNECTED, timeout=4)
                if raw:
                    macs = re.findall(
                        r"[A-Z]([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})", raw,
                    )
                    state.ble_accessories = [{"mac": m.upper()} for m in macs]
            except Exception as err:
                _LOGGER.debug("M9098 poll failed: %s", err)

    # --- Firmware update overrides --------------------------------------

    async def get_firmware_versions(self, coordinator) -> dict[str, str]:
        """Per-board (M99 / M1199 / M2099) versions for cloud-update check.

        Returns an empty dict unless ALL three boards have a cached
        version on the coordinator. When the device is powered off
        the M2003 poll only stitches in the boards that responded
        (often just Main); sending an incomplete dict to the cloud
        API would make it report stale latest-versions for the
        missing boards and the Update entity would flip to "update
        available" against a phantom mismatch.
        """
        model = coordinator.model
        if not model.firmware_multi_package or not model.firmware_board_ids:
            return (
                {"main": coordinator.firmware_version}
                if coordinator.firmware_version else {}
            )
        ids = model.firmware_board_ids
        sources = (
            coordinator.firmware_version,
            coordinator.laser_firmware,
            coordinator.wifi_firmware,
        )
        if not all(sources[: len(ids)]):
            return {}
        return {board_id: src for board_id, src in zip(ids, sources)}

    async def flash_firmware(
        self,
        files: list[FirmwareFile],
        blobs: list[bytes],
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Multi-board flash: per-board upload + burn trigger + progress poll.

        Wire-shape verified against a Studio v1.6.8 packet capture of a
        real S1 laser-MCU firmware update (see the sniff findings in
        docs/PROTOCOL.md, S1 section). For each board in turn:

        1. ``M322 S1`` — canWriteData pre-check (best-effort; Studio
           ignores a timeout and moves on).
        2. ``POST /upload?filename=<path>&md5=<md5>`` — **raw firmware
           bytes as body**, ``Content-Type: multipart/form-data``
           (mislabeled by Studio itself, no boundary — S1 firmware
           reads the body as raw bytes matching Content-Length).
        3. ``GET /burn?code=<burnType>`` fires roughly 3 s after the
           /upload starts (Studio pipelines burn onto the same TCP
           keep-alive connection before /upload finishes). S1 replies
           ``{"result":"ok"}``.
        4. Poll ``/system?action=get_upgrade_progress`` every ~5 s.
           Response ``{"curr_progress":"<str>","total_progress":"<str>"}``
           — string-typed values, released once ``curr >= total``.

        Studio's ``enterUpgradeMode`` (``M22 S3``) is **not** issued on
        the happy path — the bundle wires it only into
        ``handleUploadError`` as a recovery step, verified against
        both Studio v1.6.8 and v1.7.23 S1 bundles.

        ``burnType`` is ``1`` for the main MCU (0x20), ``2`` for the
        laser controller (0x21), ``3`` for the WiFi/network MCU
        (0x22).
        """
        upload_url = f"http://{self.host}:{self._http_port}/upload"
        burn_url = f"http://{self.host}:{self._http_port}/burn"

        async with aiohttp.ClientSession() as session:
            for idx, (fw_file, data) in enumerate(zip(files, blobs)):
                # 1. canWriteData pre-check. Fire-and-forget: Studio's
                # `dataTransform` discards the response unless it's
                # literally ``R1`` (write blocked). We short-circuit
                # the same way — best-effort, don't gate the upload.
                try:
                    await self.send_command(
                        f"{CMD_CAN_WRITE_DATA_PREFIX} S1"
                    )
                except Exception as err:
                    _LOGGER.debug("S1 canWriteData pre-check: %s", err)

                filename = S1_FLASH_FILENAMES.get(
                    fw_file.board_id, "mcu_firmware.bin"
                )
                md5 = fw_file.md5 or hashlib.md5(data).hexdigest()

                # 2. upload the firmware blob as raw body. Studio's
                # bundle declares ``Content-Type: multipart/form-data``
                # but axios sends the Blob directly (no boundary, no
                # form-data field wrapping) — the S1 firmware reads
                # the body as ``Content-Length`` raw bytes. Sending a
                # real multipart-encoded body writes the boundary
                # markers + Content-Disposition header bytes into
                # flash memory and bricks the MCU. Match Studio
                # exactly.
                async with session.post(
                    upload_url,
                    data=data,
                    params={"filename": filename, "md5": md5},
                    headers={"Content-Type": "multipart/form-data"},
                    timeout=aiohttp.ClientTimeout(total=600),
                ) as resp:
                    if resp.status != 200:
                        raise RuntimeError(
                            f"S1 /upload HTTP {resp.status} for "
                            f"{fw_file.board_id}"
                        )
                    body = await resp.text()
                    try:
                        payload = json.loads(body) if body else {}
                    except (ValueError, TypeError):
                        payload = {}
                    if payload.get("result") != "ok":
                        raise RuntimeError(
                            f"S1 /upload rejected for "
                            f"{fw_file.board_id}: {body!r}"
                        )

                # 3. wait 3s before triggering burn — matches the
                # Studio packet-capture timing exactly (Studio starts
                # /burn 3 s after /upload begins; we wait for /upload
                # to complete first then sleep 3 s, giving the S1
                # firmware time to finish buffering).
                await asyncio.sleep(3)

                # Per-board progress scaling for the burn phase.
                board_count = max(len(files), 1)
                base = idx / board_count
                step = 1.0 / board_count

                def _scaled_cb(f: float) -> None:
                    if progress_cb is not None:
                        progress_cb(min(base + f * step, 1.0))

                # 4. trigger flash via GET /burn?code=<burnType>
                async with session.get(
                    burn_url,
                    params={"code": fw_file.burn_type},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    if resp.status != 200:
                        raise RuntimeError(
                            f"S1 /burn HTTP {resp.status} for "
                            f"{fw_file.board_id}"
                        )
                    body = await resp.text()
                    try:
                        payload = json.loads(body) if body else {}
                    except (ValueError, TypeError):
                        payload = {}
                    if payload.get("result") != "ok":
                        raise RuntimeError(
                            f"S1 /burn rejected for "
                            f"{fw_file.board_id}: {body!r}"
                        )

                # 5. wait 3s after burn trigger, then poll progress.
                await asyncio.sleep(3)
                await self._poll_flash_progress(_scaled_cb)

                if progress_cb is not None:
                    progress_cb(min(base + step, 1.0))

    async def _poll_flash_progress(
        self,
        progress_cb: Callable[[float], None] | None,
    ) -> None:
        """Block on /system?action=get_upgrade_progress until the burn finishes.

        Polls every 2 s, optionally pushing the fractional progress to
        ``progress_cb``. Returns once ``curr_progress >= total_progress``.
        Bails after 5 minutes of consecutive failures so a stuck burn
        doesn't pin the install task forever.
        """
        url = (
            f"http://{self.host}:{self._http_port}"
            f"/system?action={HTTP_ACTION_UPGRADE_PROGRESS}"
        )
        max_consecutive_errors = 30  # ~60 s of failures
        errors = 0
        async with aiohttp.ClientSession() as session:
            while True:
                try:
                    async with session.get(
                        url, timeout=aiohttp.ClientTimeout(total=5)
                    ) as resp:
                        if resp.status == 200:
                            payload = await resp.json(content_type=None)
                            curr = int(payload.get("curr_progress", 0))
                            total = int(payload.get("total_progress", 0))
                            errors = 0
                            if total > 0:
                                if progress_cb is not None:
                                    progress_cb(min(curr / total, 1.0))
                                if curr >= total:
                                    return
                except Exception as err:
                    errors += 1
                    _LOGGER.debug("Flash progress poll error: %s", err)
                    if errors >= max_consecutive_errors:
                        raise RuntimeError(
                            f"S1 flash progress poll failed {errors}x in a row"
                        )
                await asyncio.sleep(2.0)

    async def upload_accessory_firmware(
        self,
        accessory_type_id: str,
        blob: bytes,
        md5: str,
        filename: str,
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Upload + flash firmware to a BT/wired accessory.

        Three-stage HTTP flow on the laser's main port — shared with
        REST V1 and D-series families. Delegated to the package-level
        ``_http_accessory_upload`` helper so all three implementations
        stay byte-identical.
        """
        from ..rest.protocol import _http_accessory_upload
        await _http_accessory_upload(
            base_url=f"http://{self.host}:{self._http_port}",
            accessory_type_id=accessory_type_id,
            blob=blob,
            md5=md5,
            filename=filename,
            progress_cb=progress_cb,
        )
