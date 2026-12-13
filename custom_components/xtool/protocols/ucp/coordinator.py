"""UCP family coordinator — polls the device and its newest job."""

from __future__ import annotations

import logging
from dataclasses import replace as dataclass_replace
from typing import TYPE_CHECKING

from homeassistant.exceptions import ConfigEntryAuthFailed

from ...coordinator import XtoolCoordinator
from ..base import XtoolDeviceState
from ..ws_v2.protocol import WSV2PairingFailed, WSV2PairingRequired
from .protocol import (
    JOB_CANCELED,
    JOB_FAILED,
    JOB_PAUSED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    UcpJob,
)

if TYPE_CHECKING:
    from homeassistant.components.event import EventEntity
    from homeassistant.components.sensor import SensorEntity

_LOGGER = logging.getLogger(__name__)

_JOB_END_EVENTS = {
    JOB_SUCCEEDED: "finished",
    JOB_CANCELED: "cancelled",
    JOB_FAILED: "failed",
}


class UcpCoordinator(XtoolCoordinator):
    """Coordinator for UCP devices (xTool C1)."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The newest job as the last poll saw it; None before the first poll
        self._last_job: UcpJob | None = None
        self._job_seen = False

    async def _async_poll(self) -> XtoolDeviceState:
        state = dataclass_replace(self.data) if self.data else XtoolDeviceState()
        state.available = False
        try:
            if not self.protocol.connected:
                await self.protocol.connect()
            if self._should_fetch_device_info():
                await self._fetch_device_info()
                self._device_info_fetched = True

            await self.protocol.poll_state(state)

            state.available = True
            state.device_name = self.device_name
            state.serial_number = self.serial_number
            state.firmware_version = self.firmware_version
            self._emit_job_events(self.protocol.job)  # type: ignore[attr-defined]
        except (WSV2PairingRequired, WSV2PairingFailed) as err:
            await self.protocol.disconnect()
            raise ConfigEntryAuthFailed(
                f"{self.device_name} needs to be paired again: {err}"
            ) from err
        except Exception as err:
            _LOGGER.debug("UCP poll failed: %r", err)
            self._device_info_fetched = False
            await self.protocol.disconnect()

        if state.available:
            self.data = state
        return state

    async def _fetch_device_info(self) -> None:
        info = await self.protocol.get_device_info()
        if info.serial_number and not self.serial_number:
            self.serial_number = info.serial_number
        if info.main_firmware:
            self.firmware_version = info.main_firmware

    def _emit_job_events(self, job: UcpJob | None) -> None:
        """Job events from the newest job's status changes.

        The first poll only records the job, so a restart does not
        announce a job that ended before it.
        """
        previous = self._last_job
        first = not self._job_seen
        self._last_job = job
        self._job_seen = True
        if first or job is None:
            return
        same_job = previous is not None and previous.job_id == job.job_id
        before = previous.status if same_job else ""
        if job.status == before:
            return
        attributes = {"task_id": job.job_id}
        if job.status == JOB_RUNNING:
            self._emit_event("job", "resumed" if before == JOB_PAUSED else "started", attributes)
        elif job.status == JOB_PAUSED:
            self._emit_event("job", "paused", attributes)
        elif job.status in _JOB_END_EVENTS:
            if job.error_code:
                attributes["error_code"] = job.error_code
            self._emit_event("job", _JOB_END_EVENTS[job.status], attributes)

    # --- Entity builders ----------------------------------------------------

    def build_sensors(self) -> list["SensorEntity"]:
        from .entities import build_ucp_sensors
        return build_ucp_sensors(self)

    def build_events(self) -> list["EventEntity"]:
        from .entities import build_ucp_events
        return build_ucp_events(self)
