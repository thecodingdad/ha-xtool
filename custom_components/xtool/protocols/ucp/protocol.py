"""UCP: xTool's Connect-RPC device protocol (the C1 cutting plotter).

Studio's ``UcpDeviceConnection`` (shell) and the C1 extension
(``xcs-ext-dq003``): Connect-RPC with JSON over HTTPS on port 23333
(self-signed certificate), ``POST /ucp.v1.<Service>/<Method>``.

- ``DeviceService/ListDevices`` answers without a token: the device id,
  name, code and serial number.
- ``PairingService/Pair`` ``{token, client_info}`` answers
  ``AUTH_STATE_TOKEN_AUTHORIZED`` with a permanent ``token`` and a
  ``sessionToken``, or ``AUTH_STATE_WAITING_BUTTON_CONFIRM``; then the
  server stream ``PairingService/WatchPairing`` ends with authorized,
  ``AUTH_STATE_TIMEOUT`` (15 s on the C1) or ``AUTH_STATE_DENIED``.
  With a stored token, ``Pair`` authorizes without the button.
- Every other request carries ``Authorization: Bearer <sessionToken>``;
  401 / 403 mean it expired, and a silent ``Pair`` gives a new one.
- Readings are capabilities: ``OrchestratorService/InvokeSync``
  ``{deviceId, capabilityId, operation, params, sync}`` answers
  ``{state: SUCCEEDED, result}``.
- ``EventService/SubscribeEvents`` streams events: status modes, the
  lid, button presses, changed settings.
- ``JobServiceV2`` lists the jobs (newest first) and pauses, resumes and
  cancels one by its id, as Studio does for a job it did not start.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import ssl
import struct
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp

from ...const import XtoolStatus
from ..base import (
    DeviceInfo,
    PairingFailed,
    PairingRequired,
    XtoolDeviceState,
    XtoolProtocol,
)

_LOGGER = logging.getLogger(__name__)

UCP_PORT = 23333
UCP_CLIENT_INFO = "HomeAssistant"
UCP_TIMEOUT = 10.0
# The event stream sends a heartbeat every 4 s. A stream can fall silent
# without closing (seen on the C1 while another session paired): after
# this long without a message it is opened again.
UCP_EVENT_SILENCE = 30.0
UCP_EVENT_RETRY = 5.0

UCP_LIST_DEVICES = "/ucp.v1.DeviceService/ListDevices"
UCP_PAIR = "/ucp.v1.PairingService/Pair"
UCP_WATCH_PAIRING = "/ucp.v1.PairingService/WatchPairing"
UCP_INVOKE = "/ucp.v1.OrchestratorService/InvokeSync"
UCP_SUBSCRIBE = "/ucp.v1.EventService/SubscribeEvents"
UCP_LIST_JOBS = "/ucp.v1.JobServiceV2/ListJobs"
UCP_JOB_CONTROL = {
    "pause": "/ucp.v1.JobServiceV2/PauseJob",
    "resume": "/ucp.v1.JobServiceV2/ResumeJob",
    "cancel": "/ucp.v1.JobServiceV2/CancelJob",
}

AUTH_AUTHORIZED = "AUTH_STATE_TOKEN_AUTHORIZED"
AUTH_WAITING_BUTTON = "AUTH_STATE_WAITING_BUTTON_CONFIRM"
AUTH_TIMEOUT = "AUTH_STATE_TIMEOUT"
AUTH_DENIED = "AUTH_STATE_DENIED"

# Capabilities read, as Studio's C1 extension reads them
CAP_STATUS = "/sys/device/status/main@1"
CAP_SUMMARY = "/sys/device/summary/main@1"
CAP_LID = "/dev/sensor/lid/main@1"
CAP_TOOLHEAD = "/core/device/toolhead@1"
CAP_WLAN = "/dev/net/wlan/main@1"
CAP_PREFERENCES = "/sys/preferences/main@1"

# Status, lid and the job's progress every poll; the summary (ink,
# statistics, firmware), the tools, Wi-Fi and the settings every sixth
SLOW_POLL_EVERY = 6

# The settings Studio's C1 extension shows, by the device's key: scan
# precision and automatic feed (device settings), the print head's
# maintenance before and after printing and on a schedule (ink
# maintenance page)
PREFERENCES = (
    "cis_dpi", "auto_feed",
    "ink_pre_print_enabled", "ink_post_print_enabled", "ink_scheduled_enabled",
)

# JobServiceV2's job states. A job waits (queued) until it starts, the
# C1's button starts it when ``auto_start`` is off.
_JOB_ACTIVE = ("JOB_QUEUED", "JOB_RUNNING", "JOB_PAUSED")
_JOB_ENDED = {"JOB_SUCCEEDED": "finished", "JOB_CANCELED": "cancelled", "JOB_FAILED": "failed"}
# The states a job can be paused, resumed and cancelled in; in any other,
# the C1 refuses (``failed_precondition``, JOB_INVALID_STATE_TRANSITION)
_JOB_CONTROL_FROM = {"pause": ("JOB_RUNNING",), "resume": ("JOB_PAUSED",), "cancel": _JOB_ACTIVE}

# Studio's C1 status (``cI``): sleep and idle are Idle in Studio, job_ready
# is ready to start, working runs a job, running with sub mode
# ``processing`` too, running otherwise prepares it (Studio's measuring
# step), paused is paused.
_MODES: dict[str, XtoolStatus] = {
    "idle": XtoolStatus.IDLE,
    "sleep": XtoolStatus.SLEEPING,
    "job_ready": XtoolStatus.PROCESSING_READY,
    "working": XtoolStatus.PROCESSING,
    "paused": XtoolStatus.PAUSED,
}

# The button's events and the event types they show as: a short press
# is ``Pressed`` with ``type: short``; a double click and holding it for
# 3 s are events of their own
_BUTTON_EVENTS = {
    "input.button@1.Pressed": "short_press",
    "input.button@1.DoubleClicked": "double_press",
    "input.button@1.LongPressed": "long_press",
}


def ucp_status(mode: Any, sub_mode: Any) -> XtoolStatus:
    """The device's ``mode`` / ``sub_mode`` as Studio shows them."""
    mode = str(mode or "").lower()
    if mode == "running":
        return XtoolStatus.PROCESSING if str(sub_mode or "").lower() == "processing" else XtoolStatus.MEASURING
    return _MODES.get(mode, XtoolStatus.UNKNOWN)


class UcpError(RuntimeError):
    """A Connect error (``{code, message}``) or a failed capability."""

    def __init__(self, path: str, code: str, message: str) -> None:
        super().__init__(f"UCP {path}: {code}: {message}")
        self.code = code


class UcpUnauthorized(UcpError):
    """The session token is missing or expired (HTTP 401 / 403)."""


def _ssl_context() -> ssl.SSLContext:
    # The device's certificate is self-signed, as for the WS-V2 lasers
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _envelope(message: dict[str, Any]) -> bytes:
    """A Connect streaming envelope: flags, length, JSON."""
    data = json.dumps(message).encode()
    return struct.pack(">BI", 0, len(data)) + data


class UcpProtocol(XtoolProtocol):
    """Connect-RPC client for one UCP device."""

    PAIRING = True

    def __init__(self, host: str, port: int = UCP_PORT) -> None:
        super().__init__(host)
        self._base = f"https://{host}:{port}"
        self._session: aiohttp.ClientSession | None = None
        self._ssl = _ssl_context()
        self._connected = False
        self._device_id = ""
        # The permanent token (stored with the entry) and this connection's
        # session token; ``on_pairing_token`` fires when the device issues
        # a new permanent one.
        self.pairing_token = ""
        self.on_pairing_token: Callable[[str], None] | None = None
        self._session_token = ""
        self._identity: dict[str, Any] = {}
        self._latest: dict[str, Any] = {}
        self._poll_counter = 0
        self._events_task: asyncio.Task[None] | None = None
        # Button presses from the event stream and job changes, until the
        # coordinator takes them
        self.pending_button_events: list[str] = []
        self.pending_job_events: list[str] = []
        # The newest job's (id, state) at the last look; None before the first
        self._job: tuple[str, str] | None = None
        self._job_task: asyncio.Task[None] | None = None
        # One look at a time, so an older reply never follows a newer one
        self._job_lock = asyncio.Lock()
        # Called after an event changed ``_latest``
        self.on_push: Callable[[], None] | None = None
        self._model: Any = None

    def set_model(self, model: Any) -> None:
        self._model = model

    @property
    def connected(self) -> bool:
        return self._connected

    # --- Transport ------------------------------------------------------

    def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _headers(self, auth: bool) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Connect-Protocol-Version": "1"}
        if auth and self._session_token:
            headers["Authorization"] = "Bearer " + self._session_token
        return headers

    async def _post(
        self, path: str, body: dict[str, Any], auth: bool = True, timeout: float = UCP_TIMEOUT,
    ) -> tuple[int, dict[str, Any]]:
        """One unary call: (HTTP status, JSON body)."""
        async with self._ensure_session().post(
            self._base + path, json=body, headers=self._headers(auth), ssl=self._ssl,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as response:
            text = await response.text()
            try:
                data = json.loads(text) if text else {}
            except ValueError:
                data = {"message": text[:200]}
            return response.status, data if isinstance(data, dict) else {}

    async def _stream(
        self, path: str, body: dict[str, Any], headers: dict[str, str], timeout: float | None,
    ) -> AsyncIterator[dict[str, Any]]:
        """A server stream: the JSON message of each envelope."""
        headers = {**headers, "Content-Type": "application/connect+json"}
        async with self._ensure_session().post(
            self._base + path, data=_envelope(body), headers=headers, ssl=self._ssl,
            timeout=aiohttp.ClientTimeout(total=timeout, sock_read=None),
        ) as response:
            if response.status != 200:
                raise UcpError(path, str(response.status), await response.text())
            buffer = b""
            async for chunk in response.content.iter_any():
                buffer += chunk
                while len(buffer) >= 5:
                    flags, size = struct.unpack(">BI", buffer[:5])
                    if len(buffer) < 5 + size:
                        break
                    data, buffer = buffer[5:5 + size], buffer[5 + size:]
                    message = json.loads(data) if data.strip() else {}
                    if flags & 2:
                        # End of stream: an error, or nothing
                        if isinstance(message.get("error"), dict):
                            error = message["error"]
                            raise UcpError(path, str(error.get("code")), str(error.get("message")))
                        return
                    yield message

    async def _call(self, path: str, body: dict[str, Any], timeout: float = UCP_TIMEOUT) -> dict[str, Any]:
        """An authorized call; a silent pairing renews an expired session."""
        for attempt in (1, 2):
            status, data = await self._post(path, body, timeout=timeout)
            if status in (401, 403) and attempt == 1:
                _LOGGER.debug("UCP %s: session token refused (%s), pairing again", self.host, status)
                await self._authorize()
                continue
            if status in (401, 403):
                raise UcpUnauthorized(path, str(data.get("code", status)), str(data.get("message", "")))
            if status != 200:
                raise UcpError(path, str(data.get("code", status)), str(data.get("message", "")))
            return data
        raise UcpError(path, "unauthenticated", "no session")

    async def invoke(self, capability: str, operation: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """``InvokeSync`` one capability operation; its ``result``."""
        reply = await self._call(UCP_INVOKE, {
            "deviceId": self._device_id, "capabilityId": capability,
            "operation": operation, "params": params or {}, "sync": True,
        })
        if reply.get("state") != "SUCCEEDED":
            raise UcpError(f"{capability} {operation}", str(reply.get("state")), str(reply.get("error", "")))
        result = reply.get("result")
        return result if isinstance(result, dict) else {}

    # --- Connection and pairing -----------------------------------------

    async def _identify(self) -> None:
        """``ListDevices`` without a token: the device id and identity."""
        status, data = await self._post(UCP_LIST_DEVICES, {"limit": 10, "offset": 0}, auth=False)
        devices = data.get("devices") if status == 200 else None
        if not devices:
            raise ConnectionError(f"UCP {self.host}: ListDevices answered {status}")
        device = devices[0]
        self._device_id = str(device.get("id", ""))
        self._identity = (device.get("capability") or {}).get("device") or {}
        self._identity.setdefault("deviceName", device.get("name", ""))

    def _authorized(self, reply: dict[str, Any]) -> None:
        self._session_token = str(reply.get("sessionToken") or "")
        token = str(reply.get("token") or "")
        if token and token != self.pairing_token:
            self.pairing_token = token
            if self.on_pairing_token is not None:
                self.on_pairing_token(token)

    async def _authorize(self) -> None:
        """Pair with the stored token, without the button."""
        body: dict[str, Any] = {"client_info": UCP_CLIENT_INFO}
        if self.pairing_token:
            body["token"] = self.pairing_token
        status, reply = await self._post(UCP_PAIR, body, auth=False)
        state = reply.get("authState")
        if state == AUTH_AUTHORIZED:
            self._authorized(reply)
            return
        if state == AUTH_WAITING_BUTTON:
            raise PairingRequired(f"{self.host} wants the button pressed")
        if state == AUTH_DENIED:
            raise PairingFailed("blocked")
        raise ConnectionError(f"UCP {self.host}: Pair answered {status} {state}")

    async def connect(self) -> None:
        await self._identify()
        await self._authorize()
        self._connected = True
        self._start_events()

    async def pair(self, timeout: float) -> None:
        """Connect, waiting up to ``timeout`` s for the button press."""
        await self._identify()
        body: dict[str, Any] = {"client_info": UCP_CLIENT_INFO}
        if self.pairing_token:
            body["token"] = self.pairing_token
        _, reply = await self._post(UCP_PAIR, body, auth=False)
        if reply.get("authState") == AUTH_WAITING_BUTTON:
            reply = {}
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(timeout):
                    async for event in self._stream(
                        UCP_WATCH_PAIRING, {},
                        {"Connect-Protocol-Version": "1", "x-pair-client": UCP_CLIENT_INFO}, timeout,
                    ):
                        if event.get("authState") in (AUTH_AUTHORIZED, AUTH_TIMEOUT, AUTH_DENIED):
                            reply = event
                            break
        state = reply.get("authState")
        if state == AUTH_DENIED:
            raise PairingFailed("blocked")
        if state != AUTH_AUTHORIZED:
            raise PairingFailed("timeout")
        self._authorized(reply)
        self._connected = True
        self._start_events()

    async def disconnect(self) -> None:
        self._connected = False
        for task in (self._events_task, self._job_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._events_task = self._job_task = None
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    # --- Identity -------------------------------------------------------

    async def get_device_info(self) -> DeviceInfo:
        if not self._identity:
            await self._identify()
        info = DeviceInfo()
        info.serial_number = str(self._identity.get("sn", ""))
        info.device_name = str(self._identity.get("deviceName", ""))
        info.mac_address = str(self._identity.get("macAddress", ""))
        if self._connected:
            with contextlib.suppress(Exception):
                summary = await self.invoke(CAP_SUMMARY, "Get")
                self._apply_summary(summary)
        info.main_firmware = str(self._latest.get("firmware", ""))
        return info

    async def get_version(self) -> str | None:
        return self._latest.get("firmware") or None

    # --- Polling ----------------------------------------------------------

    async def poll_state(self, state: XtoolDeviceState) -> None:
        if not self._connected:
            await self.connect()
        self._apply_status(await self.invoke(CAP_STATUS, "Get"))
        lid = await self.invoke(CAP_LID, "GetState")
        if isinstance(lid.get("closed"), bool):
            self._latest["cover_open"] = not lid["closed"]
        if self._poll_counter % SLOW_POLL_EVERY == 0:
            await self._poll_slow()
        if self._job is None or self._job[1] in _JOB_ACTIVE or self._busy():
            await self._look_at_jobs()
        self._poll_counter += 1
        self.apply_latest_to_state(state)

    async def _poll_slow(self) -> None:
        self._apply_summary(await self.invoke(CAP_SUMMARY, "Get"))
        with contextlib.suppress(UcpError):
            self._apply_toolheads(await self.invoke(CAP_TOOLHEAD, "GetStatus"))
        with contextlib.suppress(UcpError):
            wlan = await self.invoke(CAP_WLAN, "GetStatus")
            if isinstance(wlan.get("signal"), int):
                self._latest["wifi_signal"] = wlan["signal"]
        with contextlib.suppress(UcpError):
            self._apply_preferences(await self.invoke(CAP_PREFERENCES, "Get"))

    def _busy(self) -> bool:
        return self._latest.get("mode") not in (None, "idle", "sleep")

    def _apply_status(self, status: dict[str, Any]) -> None:
        """``device.status@1``: mode, sub mode, material, the job's progress, an error."""
        if "mode" in status:
            self._set_mode(status.get("mode"), status.get("sub_mode"))
            # Studio shows the error of the ``error`` mode by its code
            code = status.get("error_code")
            self._latest["error_code"] = str(code) if code and self._latest["alarm_present"] else "none"
        if isinstance(status.get("material_loaded"), bool):
            self._latest["material_loaded"] = status["material_loaded"]
        progress = status.get("progress")
        if isinstance(progress, (int, float)):
            # 0-1 while a job runs; the last job's stays at 1 afterwards
            self._latest["task_progress"] = round(float(progress) * 100, 1)

    def _set_mode(self, mode: Any, sub_mode: Any) -> None:
        self._latest["mode"] = str(mode or "").lower()
        self._latest["status"] = ucp_status(mode, sub_mode)
        self._latest["alarm_present"] = self._latest["mode"] == "error"

    def _apply_preferences(self, preferences: dict[str, Any]) -> None:
        self._latest["device_config"] = {
            **self._latest.get("device_config", {}),
            **{key: preferences[key] for key in PREFERENCES if key in preferences},
        }

    async def set_preference(self, key: str, value: Any) -> None:
        """Write one setting, as Studio does (``Set`` with ``{key: value}``)."""
        result = await self.invoke(CAP_PREFERENCES, "Set", {key: value})
        if result.get("success") is not True:
            raise UcpError(f"{CAP_PREFERENCES} Set", "failed", str(result))
        self._apply_preferences({key: value})

    # --- Jobs -------------------------------------------------------------

    async def _newest_job(self) -> dict[str, Any]:
        reply = await self._call(UCP_LIST_JOBS, {"limit": 1})
        jobs = reply.get("jobs") or []
        return jobs[0] if jobs else {}

    async def _look_at_jobs(self) -> None:
        """The newest job; its changes become job events."""
        async with self._job_lock:
            job = await self._newest_job()
            self._track_job(str(job.get("jobId") or ""), str(job.get("status") or ""))

    def _track_job(self, job_id: str, state: str) -> None:
        last, self._job = self._job, (job_id, state)
        if last is None or last == self._job:
            # The first look sees what ended before
            return
        before = last[1] if job_id == last[0] else ""
        if state in ("JOB_RUNNING", "JOB_PAUSED") and before in ("", "JOB_QUEUED"):
            self.pending_job_events.append("started")
        if state == "JOB_PAUSED":
            self.pending_job_events.append("paused")
        elif state == "JOB_RUNNING" and before == "JOB_PAUSED":
            self.pending_job_events.append("resumed")
        elif state in _JOB_ENDED:
            self.pending_job_events.append(_JOB_ENDED[state])

    def _look_at_jobs_soon(self) -> None:
        """After a mode change: look at the job now, not at the next poll."""
        if self._job_task is None or self._job_task.done():
            self._job_task = asyncio.get_running_loop().create_task(
                self._look_now(), name=f"xTool UCP job {self.host}",
            )

    async def _look_now(self) -> None:
        try:
            await self._look_at_jobs()
        except (UcpError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("UCP %s: job list not read: %s", self.host, err)
            return
        if self.pending_job_events and self.on_push is not None:
            self.on_push()

    async def control_job(self, action: str) -> bool:
        """Pause, resume or cancel the newest job; False when it cannot be."""
        job = await self._newest_job()
        if job.get("status") not in _JOB_CONTROL_FROM[action]:
            return False
        await self._call(UCP_JOB_CONTROL[action], {"jobId": job["jobId"]})
        return True

    def _apply_summary(self, summary: dict[str, Any]) -> None:
        firmware = (summary.get("firmware") or {}).get("package_version")
        if firmware:
            self._latest["firmware"] = str(firmware)
        remaining = (summary.get("ink_status") or {}).get("remaining") or {}
        for color in ("c", "m", "y", "k"):
            percent = (remaining.get(color) or {}).get("pct")
            if isinstance(percent, (int, float)):
                self._latest[f"inkjet_ink_{color}"] = round(percent)
        statistics = summary.get("working_statistics") or {}
        for key, field in (
            ("job_count", "session_count"),
            ("working_time_seconds", "working_seconds"),
            ("standby_time_seconds", "standby_seconds"),
            ("last_work_duration_seconds", "last_job_time_seconds"),
        ):
            if isinstance(statistics.get(key), int):
                self._latest[field] = statistics[key]

    def _apply_toolheads(self, toolheads: dict[str, Any]) -> None:
        """The tool in slot A (print head) and slot B (blade, pen, foil)."""
        for slot in toolheads.get("slots") or ():
            field = {"A": "tool_slot_a", "B": "tool_slot_b"}.get(str(slot.get("slot_id", "")).upper())
            if field is not None:
                self._latest[field] = str(slot.get("type_name") or "") if slot.get("installed") else "none"

    _STATE_FIELDS = (
        "status", "cover_open", "material_loaded", "task_progress", "wifi_signal",
        "inkjet_ink_c", "inkjet_ink_m", "inkjet_ink_y", "inkjet_ink_k",
        "session_count", "working_seconds", "standby_seconds", "last_job_time_seconds",
        "tool_slot_a", "tool_slot_b", "alarm_present", "error_code", "device_config",
    )

    def apply_latest_to_state(self, state: XtoolDeviceState) -> None:
        for field in self._STATE_FIELDS:
            if field in self._latest:
                setattr(state, field, self._latest[field])

    # --- Events -----------------------------------------------------------

    def _start_events(self) -> None:
        if self._events_task is None or self._events_task.done():
            self._events_task = asyncio.get_running_loop().create_task(
                self._run_events(), name=f"xTool UCP events {self.host}",
            )

    async def _run_events(self) -> None:
        """Follow the event stream while connected; open it again when it ends or falls silent."""
        while self._connected:
            try:
                await self._follow_events()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("UCP %s event stream ended: %r", self.host, err)
            await asyncio.sleep(UCP_EVENT_RETRY)

    async def _follow_events(self) -> None:
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(UCP_EVENT_SILENCE) as silence:
            async for event in self._stream(
                UCP_SUBSCRIBE, {"deviceIds": [self._device_id]},
                {"Connect-Protocol-Version": "1", "Authorization": "Bearer " + self._session_token},
                None,
            ):
                silence.reschedule(loop.time() + UCP_EVENT_SILENCE)
                if self.dispatch_event(event) and self.on_push is not None:
                    self.on_push()

    def dispatch_event(self, message: dict[str, Any]) -> bool:
        """Apply one event; True when it changed something to show."""
        event = message.get("event", message)
        topic = str(event.get("topic", ""))
        payload = (event.get("trait") or {}).get("payload") or {}
        if topic == "device.status@1.snapshot":
            self._apply_status(payload)
            return True
        if topic == "device.status@1.mode_changed":
            self._set_mode(payload.get("current_mode"), payload.get("current_sub_mode"))
            if not self._latest["alarm_present"]:
                self._latest["error_code"] = "none"
            self._look_at_jobs_soon()
            return True
        if topic.startswith("sensor.lid@1.") and isinstance(payload.get("closed"), bool):
            self._latest["cover_open"] = not payload["closed"]
            return True
        if topic == "sys.device.preferences@1.Changed":
            changes = payload.get("changes") or {}
            self._apply_preferences(changes)
            return any(key in changes for key in PREFERENCES)
        press = _BUTTON_EVENTS.get(topic)
        if press == "short_press" and payload.get("type") != "short":
            press = None
        if press is not None:
            self.pending_button_events.append(press)
            return True
        return False
