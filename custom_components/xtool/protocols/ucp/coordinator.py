"""UCP family coordinator: capability polls plus the event stream."""

from __future__ import annotations

import logging
from dataclasses import replace as dataclass_replace
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed

from ...coordinator import XtoolCoordinator
from ..base import PairingFailed, PairingRequired, XtoolDeviceState
from .protocol import UcpUnauthorized

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor import BinarySensorEntity
    from homeassistant.components.button import ButtonEntity
    from homeassistant.components.event import EventEntity
    from homeassistant.components.select import SelectEntity
    from homeassistant.components.sensor import SensorEntity
    from homeassistant.components.switch import SwitchEntity
    from homeassistant.components.update import UpdateEntity

_LOGGER = logging.getLogger(__name__)


class UcpCoordinator(XtoolCoordinator):
    """Coordinator for the UCP devices (xTool C1)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.protocol.set_model(self.model)
        # Events (status, lid, button) show at once, between polls
        self.protocol.on_push = self._on_protocol_push

    def _on_protocol_push(self) -> None:
        self._drain_events()
        if self.data is None:
            return
        state = dataclass_replace(self.data)
        self.protocol.apply_latest_to_state(state)
        self.data = state
        # Not async_set_updated_data: that would reschedule the poll
        self.async_update_listeners()

    def _drain_events(self) -> None:
        presses, self.protocol.pending_button_events = self.protocol.pending_button_events, []
        for press in presses:
            self._emit_event("button", press)
        changes, self.protocol.pending_job_events = self.protocol.pending_job_events, []
        for change in changes:
            self._emit_event("job", change)

    async def _async_poll(self) -> XtoolDeviceState:
        # The last values stay shown across an outage; available only
        # after a successful poll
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
            self._drain_events()
        except (PairingRequired, PairingFailed, UcpUnauthorized) as err:
            await self.protocol.disconnect()
            # The device forgot this client: pair again with the button
            raise ConfigEntryAuthFailed(f"{self.device_name} needs to be paired again: {err}") from err
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Error polling xTool UCP device: %r", err)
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
        if info.mac_address:
            self.mac_address = info.mac_address

    # --- Entity builders ----------------------------------------------------

    def build_sensors(self) -> list["SensorEntity"]:
        from .entities import build_ucp_sensors
        return build_ucp_sensors(self)

    def build_binary_sensors(self) -> list["BinarySensorEntity"]:
        from .entities import build_ucp_binary_sensors
        return build_ucp_binary_sensors(self)

    def build_buttons(self) -> list["ButtonEntity"]:
        from .entities import build_ucp_buttons
        return build_ucp_buttons(self)

    def build_switches(self) -> list["SwitchEntity"]:
        from .entities import build_ucp_switches
        return build_ucp_switches(self)

    def build_selects(self) -> list["SelectEntity"]:
        from .entities import build_ucp_selects
        return build_ucp_selects(self)

    def build_events(self) -> list["EventEntity"]:
        from .entities import build_ucp_events
        return build_ucp_events(self)

    def build_updates(self) -> list["UpdateEntity"]:
        from .entities import build_ucp_updates
        return build_ucp_updates(self)
