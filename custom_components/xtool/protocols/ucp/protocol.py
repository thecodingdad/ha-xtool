"""UCP protocol — Connect-RPC (JSON over HTTPS, port 23333).

Lasers and cutters on the UCP firmware line (the C1, device code
``DQ003``) answer neither the REST routes nor the port-28900 WebSocket.
Studio talks to them over Connect-RPC: ``POST
https://<host>:23333/ucp.v1.<Service>/<Method>`` with a JSON body, the
session token as ``Authorization: Bearer``. See ``docs/PROTOCOL.md``,
section "UCP".
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import aiohttp

from ...const import XtoolStatus
from ..base import DeviceInfo, XtoolDeviceState, XtoolProtocol
from ..ws_v2.protocol import WSV2PairingFailed, WSV2PairingRequired

_LOGGER = logging.getLogger(__name__)

UCP_PORT = 23333
REQUEST_TIMEOUT = 10.0
# Studio sends its own name; the device shows it with the pairing request.
CLIENT_INFO = "HomeAssistant"
# The fields the poll needs: Studio's full device record carries the
# capability spec bundles (tens of kB).
DEVICE_READ_MASK = "id,name,status,firmwareVersion,capability.device.sn"

AUTH_AUTHORIZED = "AUTH_STATE_TOKEN_AUTHORIZED"
AUTH_WAITING = "AUTH_STATE_WAITING_BUTTON_CONFIRM"
AUTH_TIMEOUT = "AUTH_STATE_TIMEOUT"
AUTH_DENIED = "AUTH_STATE_DENIED"

JOB_QUEUED = "JOB_QUEUED"
JOB_RUNNING = "JOB_RUNNING"
JOB_PAUSED = "JOB_PAUSED"
JOB_SUCCEEDED = "JOB_SUCCEEDED"
JOB_FAILED = "JOB_FAILED"
JOB_CANCELED = "JOB_CANCELED"
JOB_ENDED = (JOB_SUCCEEDED, JOB_FAILED, JOB_CANCELED)

_DEVICE_STATUS = {
    "DEVICE_STATUS_IDLE": XtoolStatus.IDLE,
    "DEVICE_STATUS_BUSY": XtoolStatus.BUSY,
    "DEVICE_STATUS_MAINTENANCE": XtoolStatus.BUSY,
}


class UcpRequestError(ConnectionError):
    """The device answered an RPC with an error code."""

    def __init__(self, path: str, status: int, code: str) -> None:
        super().__init__(f"{path}: HTTP {status} {code}")
        self.status = status
        self.code = code


@dataclass
class UcpJob:
    """The newest job the device lists."""

    job_id: str
    status: str
    progress: float | None
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str = ""


def parse_time(value: str | None) -> datetime | None:
    """RFC 3339 with nanoseconds, as the device writes it."""
    if not value:
        return None
    head, _, frac = value.rstrip("Z").partition(".")
    try:
        return datetime.fromisoformat(f"{head}.{(frac + '000000')[:6]}").replace(tzinfo=UTC)
    except ValueError:
        return None


def parse_job(raw: dict[str, Any]) -> UcpJob:
    error = raw.get("error") or {}
    progress = raw.get("progress")
    return UcpJob(
        job_id=str(raw.get("jobId", "")),
        status=str(raw.get("status", "")),
        progress=float(progress) * 100 if progress is not None else None,
        started_at=parse_time(raw.get("startedAt")),
        finished_at=parse_time(raw.get("finishedAt")),
        error_code=str(error.get("code", "")),
    )


def job_seconds(job: UcpJob, now: datetime) -> int:
    """Seconds since the job started, up to its end."""
    if job.started_at is None:
        return 0
    end = job.finished_at or now
    return max(0, int((end - job.started_at).total_seconds()))


class UcpProtocol(XtoolProtocol):
    """Connect-RPC client for UCP devices."""

    def __init__(self, host: str) -> None:
        super().__init__(host)
        self._base_url = f"https://{host}:{UCP_PORT}"
        self._session: aiohttp.ClientSession | None = None
        self._session_token = ""
        # The permanent token the device issues on pairing; kept in the
        # config entry so a restart pairs again without a button press.
        self.pairing_token = ""
        self.on_pairing_token: Callable[[str], None] | None = None
        self.device_id = ""
        self.job: UcpJob | None = None

    @property
    def connected(self) -> bool:
        return bool(self._session_token)

    async def connect(self) -> None:
        """Pair silently with the stored token; a missing or refused token
        needs the button on the device (``pair``)."""
        if not self.pairing_token:
            raise WSV2PairingRequired("UCP device has no pairing token")
        reply = await self._pair_request()
        if reply.get("authState") != AUTH_AUTHORIZED:
            raise WSV2PairingRequired(
                f"UCP device refused the stored token: {reply.get('authState')}"
            )
        self._take_tokens(reply)

    async def pair(self, timeout: float) -> None:
        """Pair, waiting up to ``timeout`` for the button on the device."""
        reply = await self._pair_request()
        if reply.get("authState") == AUTH_WAITING:
            reply = await asyncio.wait_for(self._watch_pairing(), timeout)
        state = reply.get("authState")
        if state == AUTH_AUTHORIZED:
            self._take_tokens(reply)
            return
        raise WSV2PairingFailed("timeout" if state in (AUTH_TIMEOUT, AUTH_WAITING) else "blocked")

    async def disconnect(self) -> None:
        self._session_token = ""
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def get_version(self) -> str | None:
        device = await self._device()
        return device.get("firmwareVersion") or None

    async def get_device_info(self) -> DeviceInfo:
        device = await self._device()
        identity = (device.get("capability") or {}).get("device") or {}
        return DeviceInfo(
            serial_number=identity.get("sn", ""),
            device_name=device.get("name", ""),
            main_firmware=device.get("firmwareVersion", ""),
        )

    async def poll_state(self, state: XtoolDeviceState) -> None:
        device = await self._device()
        jobs = (await self._call(
            "JobServiceV2/ListJobs", {"limit": 1},
        )).get("jobs") or []
        self.job = parse_job(jobs[0]) if jobs else None
        state.status = self._status(device.get("status", ""))
        job = self.job
        if job is None:
            state.task_id = ""
            state.task_time = 0
            state.task_progress = None
            return
        now = datetime.now(UTC)
        state.task_id = job.job_id
        state.task_progress = job.progress
        state.task_time = job_seconds(job, now)
        if job.status in JOB_ENDED and job.finished_at is not None:
            state.last_job_time_seconds = job_seconds(job, now)

    def _status(self, device_status: str) -> XtoolStatus:
        """The job decides while one runs; the device's own state otherwise."""
        job = self.job
        if job is not None and job.status == JOB_RUNNING:
            return XtoolStatus.PROCESSING
        if job is not None and job.status == JOB_PAUSED:
            return XtoolStatus.PAUSED
        return _DEVICE_STATUS.get(device_status, XtoolStatus.UNKNOWN)

    # --- Transport ----------------------------------------------------------

    def _http(self) -> aiohttp.ClientSession:
        if self._session is None:
            # The device presents a self-signed certificate, as Studio
            # accepts it.
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=False),
            )
        return self._session

    def _take_tokens(self, reply: dict[str, Any]) -> None:
        self._session_token = reply.get("sessionToken", "")
        token = reply.get("token", "")
        if token and token != self.pairing_token:
            self.pairing_token = token
            if self.on_pairing_token is not None:
                self.on_pairing_token(token)

    async def _device(self) -> dict[str, Any]:
        devices = (await self._call(
            "DeviceService/ListDevices",
            {"limit": 10, "readMask": DEVICE_READ_MASK},
        )).get("devices") or []
        if not devices:
            raise ConnectionError("UCP device lists no device")
        self.device_id = str(devices[0].get("id", ""))
        return devices[0]

    async def _pair_request(self) -> dict[str, Any]:
        body: dict[str, Any] = {"client_info": CLIENT_INFO}
        if self.pairing_token:
            body["token"] = self.pairing_token
        return await self._post("PairingService/Pair", body, auth=False)

    async def _call(self, method: str, body: dict[str, Any]) -> dict[str, Any]:
        """An RPC with the session token; a lapsed session (the device ends
        them after 7 days) is renewed once with the stored token."""
        try:
            return await self._post(method, body, auth=True)
        except UcpRequestError as err:
            if err.status not in (401, 403):
                raise
        await self.connect()
        return await self._post(method, body, auth=True)

    async def _post(
        self, method: str, body: dict[str, Any], *, auth: bool,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "Connect-Protocol-Version": "1"}
        if auth:
            headers["Authorization"] = f"Bearer {self._session_token}"
        path = f"/ucp.v1.{method}"
        async with self._http().post(
            self._base_url + path,
            data=json.dumps(body),
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            text = await resp.text()
            if resp.status != 200:
                try:
                    code = json.loads(text).get("code", "")
                except ValueError:
                    code = text[:100]
                raise UcpRequestError(path, resp.status, code)
            return json.loads(text) if text else {}

    async def identify(self) -> dict[str, Any] | None:
        """The device record without a session, or None when nothing
        answers UCP at this address. The device lists itself to anyone
        (id, name and serial; no status or firmware without a session)."""
        try:
            devices = (await self._post(
                "DeviceService/ListDevices",
                {"limit": 10, "readMask": DEVICE_READ_MASK},
                auth=False,
            )).get("devices") or []
        except (aiohttp.ClientError, TimeoutError, UcpRequestError, ValueError):
            return None
        finally:
            await self.disconnect()
        return devices[0] if devices else None

    async def _watch_pairing(self) -> dict[str, Any]:
        """Server stream of pairing states until the device ends it."""
        frame = b"{}"
        headers = {
            "Content-Type": "application/connect+json",
            "Connect-Protocol-Version": "1",
            "x-pair-client": CLIENT_INFO,
        }
        last: dict[str, Any] = {}
        async with self._http().post(
            f"{self._base_url}/ucp.v1.PairingService/WatchPairing",
            data=b"\x00" + struct.pack(">I", len(frame)) + frame,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=None, sock_read=None),
        ) as resp:
            if resp.status != 200:
                raise UcpRequestError("WatchPairing", resp.status, "")
            buffer = b""
            async for chunk in resp.content.iter_any():
                buffer += chunk
                while len(buffer) >= 5:
                    flags = buffer[0]
                    length = struct.unpack(">I", buffer[1:5])[0]
                    if len(buffer) < 5 + length:
                        break
                    payload = buffer[5:5 + length]
                    buffer = buffer[5 + length:]
                    if flags & 2:
                        # End of stream: no terminal state follows
                        return last
                    message = json.loads(payload) if payload else {}
                    last = message
                    if message.get("authState") in (AUTH_AUTHORIZED, AUTH_TIMEOUT, AUTH_DENIED):
                        return message
        return last
