"""DataUpdateCoordinator base class for xTool laser devices.

Each protocol family ships its own coordinator subclass in
``protocols/<family>/coordinator.py``. The subclass owns the polling
loop (``_async_poll``), device-info fetch (``_fetch_device_info``),
all family-specific state (e.g. AP2, XCS, laser/wifi firmware versions,
workspace dims), and the ``build_<platform>()`` factories.

The base only carries cross-cutting state every family populates plus a
small set of generic helpers.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from dataclasses import replace as dataclass_replace
from datetime import timedelta
import asyncio
import time
from typing import TYPE_CHECKING, Any, TypeVar

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.const import CONF_HOST
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import discovery_flow
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    DEFAULT_DONGLE_POLL_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STATS_POLL_INTERVAL,
    DOMAIN,
    FIRMWARE_CHECK_INTERVAL,
    XtoolStatus,
)

# After the Power switch turns on, Status shows Initializing (not Off)
# while the laser cannot be reached yet, for at most this long
POWER_ON_STARTUP_SECONDS = 180

# Import directly from protocols.base — pulling from the protocols package
# would eagerly load every family's __init__.py, which in turn loads each
# family's models.py → coordinator.py, creating an import cycle.
from .protocols.base import (
    AccessoryState,
    LaserInfo,
    XtoolDeviceModel,
    XtoolDeviceState,
    XtoolProtocol,
)

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor import BinarySensorEntity
    from homeassistant.components.image import ImageEntity
    from homeassistant.components.button import ButtonEntity
    from homeassistant.components.camera import Camera
    from homeassistant.components.event import EventEntity
    from homeassistant.components.fan import FanEntity
    from homeassistant.components.light import LightEntity
    from homeassistant.components.lock import LockEntity
    from homeassistant.components.number import NumberEntity
    from homeassistant.components.select import SelectEntity
    from homeassistant.components.sensor import SensorEntity
    from homeassistant.components.switch import SwitchEntity
    from homeassistant.components.update import UpdateEntity
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

_LOGGER = logging.getLogger(__name__)

# How long one address search listens for discovery replies, and how often
# it runs: (seconds since the laser stopped answering, interval).
ADDRESS_SEARCH_TIMEOUT = 2.0
ADDRESS_SEARCH_INTERVALS: tuple[tuple[float, float], ...] = (
    (180.0, 5.0),
    (600.0, 30.0),
    (float("inf"), 900.0),
)

_T = TypeVar("_T")

# How long a value written from Home Assistant is shown before the device
# reports it. After that the device's own value shows again: it did not
# take the write.
HOLD_SECONDS = 10.0


# M9098 → accessory type-id resolver. The numeric token in
# Studio's `getAllDangleConnectList` response indexes into the
# ``Te.*`` enum. Used by every family that exposes the F0F7
# ``/passthrough`` (REST V1, D-series) or ``/v1/parts/control``
# (WS-V2) tunnels. S1 doesn't go through this resolver — its
# accessory surface is fed directly from ``M1098`` + the
# ``M9039`` push cache (see ``S1Coordinator._poll_accessories``).
_TE_TYPE_ID_BY_NUMERIC: dict[int, str] = {
    0x32: "FireExtinguisherV1_5",
    0x34: "Purifier",
    0x3D: "AirPump",
    0x40: "AirPumpV2",
    0x45: "LargePurifier",  # the SafetyPro AP2, Studio's LargePurifier
    0x46: "DuctFan",
    0x4A: "Dongle",
    0x4B: "UvSensor",
    0x4C: "LargePurifierV3",
    0x4E: "DuctFanV3",
    0x52: "SafetyFireBoxPro",
    0x53: "MultiFunctionalBase",
    0x54: "BackpackPurifier",
}


def _resolve_type_id(row: dict[str, Any]) -> str | None:
    """Map an M9098 row to an :class:`AccessoryDefinition` type id.

    Unknown ids return ``None`` and are filtered out by the
    accessory walk; the registry extends as new types land in
    issue-tracker logs.
    """
    raw = row.get("type_id_raw")
    if not isinstance(raw, (int, float)):
        return None
    return _TE_TYPE_ID_BY_NUMERIC.get(int(raw))


class XtoolCoordinator(DataUpdateCoordinator[XtoolDeviceState]):
    """Base coordinator. One subclass per protocol family."""

    @property
    def firmware_version(self) -> str:
        """The laser's firmware version, as last read from the device."""
        return self._firmware_version

    @firmware_version.setter
    def firmware_version(self, value: str) -> None:
        """Store a new version and show it on the device page.

        The device registry takes ``sw_version`` from the entities only
        when the entry loads, so a firmware update made outside Home
        Assistant (for example in xTool Studio) kept showing the old
        version until a reload.
        """
        changed = value != getattr(self, "_firmware_version", value)
        self._firmware_version = value
        device_id = getattr(self, "laser_device_id", None)
        if not changed or not value or device_id is None:
            return
        from homeassistant.helpers import device_registry as dr

        dr.async_get(self.hass).async_update_device(device_id, sw_version=value)

    def __init__(
        self,
        hass: HomeAssistant,
        protocol: XtoolProtocol,
        device_name: str,
        serial_number: str,
        firmware_version: str,
        model: XtoolDeviceModel,
        power_switch_entity_id: str | None = None,
        enable_firmware_updates: bool = False,
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
        firmware_check_interval: int = FIRMWARE_CHECK_INTERVAL,
        stats_poll_interval: int = DEFAULT_STATS_POLL_INTERVAL,
        dongle_poll_interval: int = DEFAULT_DONGLE_POLL_INTERVAL,
        **_unused: Any,
    ) -> None:
        """Initialize the coordinator. Subclasses consume any extra kwargs."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{serial_number}",
            update_interval=timedelta(seconds=max(int(scan_interval), 1)),
        )
        self.host = protocol.host
        self.protocol = protocol
        self.device_name = device_name
        self.serial_number = serial_number
        self.laser_device_id: str | None = None
        self._firmware_version = firmware_version
        self.model = model
        self.laser = LaserInfo()
        self.power_switch_entity_id = power_switch_entity_id
        # When the Power switch last turned on (monotonic seconds)
        self._powered_on_at: float | None = None
        self._cancel_startup_end: CALLBACK_TYPE | None = None
        self.enable_firmware_updates = enable_firmware_updates
        self.firmware_check_interval = max(int(firmware_check_interval), 60)
        self.stats_poll_interval = max(int(stats_poll_interval), 1)
        self.dongle_poll_interval = max(int(dongle_poll_interval), 1)
        self._device_info_fetched = False
        # Counter for the periodic device-info re-fetch. Bumped on every
        # poll that skips the re-fetch; reset back to zero when a
        # re-fetch actually runs. See :meth:`_should_fetch_device_info`.
        self._device_info_refresh_counter = 0

        # mac_address is populated by S1/D-series/REST. F1 V2 leaves it empty.
        # entity.py reads it to add CONNECTION_NETWORK_MAC.
        self.mac_address: str = ""
        # Further MACs of the same laser (a P2 has one for Ethernet and one
        # for Wi-Fi); each is a device connection, so DHCP finds the laser
        # again at whichever address it shows up on.
        self.other_mac_addresses: set[str] = set()
        # While the laser does not answer, it is looked for at a new address
        # (see ``async_search_address``)
        self._unreachable_since: float | None = None
        self._next_address_search = 0.0
        self._address_search: asyncio.Task[None] | None = None
        # Shown as the Model ID on the device page when the model has no SKU
        # (the P2: Studio's Laser safety classification)
        self.model_variant: str = ""

        # Hardware board revision (e.g. "V1", "V8") from machineInfo.
        self._hardware_version: str = ""
        # WS-V2 machineInfo ``sku`` / ``machineStyle``: which hardware
        # this is, e.g. for Access control. Kept in the config entry so
        # it is known at setup while the laser is off.
        self.sku: str = ""
        self.machine_style: str = ""

        # BT-accessory dynamic-add: each per-platform setup_entry stashes its
        # ``async_add_entities`` callback here so :meth:`_dispatch_new_accessories`
        # can register newly-paired accessory entities without a config-entry
        # reload. Set of accessory keys ("<type>:<sn>") we've already built
        # entities for in this session.
        self._platform_callbacks: dict[str, "AddEntitiesCallback"] = {}
        self._known_accessory_keys: set[str] = set()
        # Accessory serial number by its Bluetooth MAC, as read from its
        # info M-code; used when that read does not answer
        self._accessory_serials: dict[str, str] = {}

        # Values written from Home Assistant that the device has not
        # reported yet: (accessory key or None, field) -> [value,
        # deadline, the value before]. See :meth:`async_write`.
        self._holds: dict[tuple[str | None, str], list[Any]] = {}

    # --- Written values -----------------------------------------------------

    @property
    def data(self) -> XtoolDeviceState:
        """The device state, with the values written but not yet reported."""
        return getattr(self, "_data", None)

    @data.setter
    def data(self, state: XtoolDeviceState) -> None:
        # Every new state passes here: each poll's, each push's
        if state is not None and getattr(self, "_holds", None):
            self._apply_holds(state)
        self._data = state

    @staticmethod
    def _target(state: XtoolDeviceState, accessory: str | None) -> Any:
        """The object a held field lives on: the state, or an accessory's fields."""
        if accessory is None:
            return state
        acc = (state.connected_accessories or {}).get(accessory)
        return None if acc is None else acc.fields

    @staticmethod
    def _get(target: Any, field: str) -> Any:
        return target.get(field) if isinstance(target, dict) else getattr(target, field, None)

    @staticmethod
    def _set(target: Any, field: str, value: Any) -> None:
        if isinstance(target, dict):
            target[field] = value
        else:
            setattr(target, field, value)

    def _apply_holds(self, state: XtoolDeviceState) -> None:
        """Keep the old value of each held field from showing again.

        A poll that began before a write, or a push sent before the
        device took it, still carries the old value. Shown, it flipped
        the control back for a moment (an F2 Ultra UV red dot went off,
        then on 24 ms later, then off at the next poll). Only the old
        value is held back: a hold ends when the device reports the
        value written, or another new value (a change made elsewhere),
        or when its time runs out (the device did not take the write).
        """
        now = time.monotonic()
        for key, (value, deadline, old) in list(self._holds.items()):
            accessory, field = key
            target = self._target(state, accessory)
            if target is None:
                del self._holds[key]
                continue
            current = self._get(target, field)
            if current == value or current != old or (deadline is not None and now >= deadline):
                del self._holds[key]
            else:
                self._set(target, field, value)

    def _show(self, values: dict[str, Any], accessory: str | None) -> None:
        """Show the values at once (not a report from the device)."""
        if self.data is None:
            return
        state = dataclass_replace(self.data)
        target = self._target(state, accessory)
        if target is not None:
            for field, value in values.items():
                self._set(target, field, value)
        self._data = state
        self.async_update_listeners()

    async def async_write(
        self,
        values: dict[str, Any],
        send: Awaitable[_T],
        accessory: str | None = None,
    ) -> _T:
        """Send a write, showing its values at once.

        ``values`` are the state fields the write changes (of the
        accessory ``accessory``, or of the laser), as the device will
        report them. They show while the write is sent, which can take
        seconds over Bluetooth, and then until the device reports them,
        for ``HOLD_SECONDS`` at most. When the write fails, the values
        from before show again.
        """
        target = self._target(self.data, accessory) if self.data is not None else None
        before = {field: self._get(target, field) for field in values} if target is not None else {}
        for field, value in values.items():
            # A second write before the device reported the first: the
            # old value is still the one the device had
            held = self._holds.get((accessory, field))
            old = held[2] if held is not None else before.get(field)
            if old == value:
                self._holds.pop((accessory, field), None)
            else:
                self._holds[(accessory, field)] = [value, None, old]
        self._show(values, accessory)
        try:
            result = await send
        except Exception:
            for field in values:
                self._holds.pop((accessory, field), None)
            self._show(before, accessory)
            raise
        # The time starts once the device has the write
        deadline = time.monotonic() + HOLD_SECONDS
        for field, value in values.items():
            hold = self._holds.get((accessory, field))
            if hold is not None and hold[0] == value:
                hold[1] = deadline
        return result

    # --- Generic helpers ----------------------------------------------------

    @property
    def power_switch_is_off(self) -> bool:
        if not self.power_switch_entity_id:
            return False
        state = self.hass.states.get(self.power_switch_entity_id)
        return state is not None and state.state == "off"

    @property
    def starting(self) -> bool:
        """Whether the laser may still be starting after the Power switch turned on."""
        return (
            self._powered_on_at is not None
            and time.monotonic() - self._powered_on_at < POWER_ON_STARTUP_SECONDS
            and not self.power_switch_is_off
        )

    @callback
    def async_track_power_switch(self) -> CALLBACK_TYPE:
        """Follow the Power switch; returns the function that stops it."""
        unsub = async_track_state_change_event(
            self.hass, [self.power_switch_entity_id], self._on_power_switch,
        )

        @callback
        def stop() -> None:
            unsub()
            self._cancel_startup_timer()

        return stop

    @callback
    def _cancel_startup_timer(self) -> None:
        if self._cancel_startup_end is not None:
            self._cancel_startup_end()
            self._cancel_startup_end = None

    @callback
    def _on_power_switch(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or (old is not None and old.state == new.state):
            return
        self._cancel_startup_timer()
        self._powered_on_at = None
        if new.state == "on" and old is not None and old.state == "off":
            self._powered_on_at = time.monotonic()
            self._cancel_startup_end = async_call_later(
                self.hass, POWER_ON_STARTUP_SECONDS, self._startup_over,
            )
        if self.data is not None and self.data.available:
            # What the last poll read is from before the power changed:
            # the laser is reachable again only once a poll answers
            self.data = dataclass_replace(self.data, available=False)
        self.async_update_listeners()

    @callback
    def _startup_over(self, _now: Any) -> None:
        self._cancel_startup_end = None
        self.async_update_listeners()

    @callback
    def async_update_listeners(self) -> None:
        if (
            self._powered_on_at is not None
            and self.data is not None
            and self.data.available
            and self.data.status is not None
        ):
            # The laser reported its first status: it has started, so losing
            # it from now on means it does not answer
            self._powered_on_at = None
            self._cancel_startup_timer()
        super().async_update_listeners()

    async def async_shutdown(self) -> None:
        self._cancel_startup_timer()
        await self.protocol.disconnect()
        await super().async_shutdown()

    @property
    def access_control_supported(self) -> bool | None:
        """Whether Studio offers Access control on this unit.

        None while the SKU (or machine style) is not known yet.
        """
        model = self.model
        if not model.has_md_mode:
            return False
        if not model.access_control_skus and not model.access_control_machine_styles:
            return True
        if not self.sku and not self.machine_style:
            return None
        return self.eu_unit

    @property
    def eu_unit(self) -> bool:
        """Whether the SKU (or machine style) is one Studio treats as an EU unit."""
        model = self.model
        return bool(self.sku) and any(self.sku.startswith(p) for p in model.access_control_skus) or (
            bool(self.machine_style) and self.machine_style in model.access_control_machine_styles
        )

    # --- Address ------------------------------------------------------------

    async def async_use_host(self, host: str) -> bool:
        """Talk to the laser at ``host`` from now on, without a reload.

        Called by the update listener when the config flow saved a new
        address. False when this laser's protocol cannot change its address
        while it runs (the entry is then reloaded).
        """
        change_host = getattr(self.protocol, "change_host", None)
        if change_host is None:
            return False
        await change_host(host)
        self.host = host
        self._unreachable_since = None
        self._next_address_search = 0.0
        await self.async_request_refresh()
        return True

    @callback
    def async_found_at(self, host: str) -> None:
        """Hand an address this laser answers at to the config flow.

        The flow's discovery step decides whether to use it (the address
        in use is kept while it answers, unless the new one is preferred)
        and, if so, saves it in the entry, as Home Assistant's own discovery
        does; the update listener then moves to it (``async_use_host``).
        """
        discovery_flow.async_create_flow(
            self.hass, DOMAIN,
            context={"source": SOURCE_INTEGRATION_DISCOVERY},
            data={CONF_HOST: host, "serial_number": self.serial_number},
        )

    @callback
    def async_search_address(self, reachable: bool) -> None:
        """Look for the laser at a new address while it does not answer.

        A laser can come back at another address: the P2 sometimes starts
        with a temporary MAC address that Home Assistant's DHCP discovery
        does not know. It answers xTool's own discovery at any address, as
        Studio finds it. Every 5 s for the first 3 min, then every 30 s up
        to 10 min, then every 15 min; never while its Power switch is off.
        """
        if (
            reachable
            or self.power_switch_is_off
            or not self.config_entry
            or not self.serial_number
        ):
            self._unreachable_since = None
            self._next_address_search = 0.0
            return
        now = time.monotonic()
        if self._unreachable_since is None:
            self._unreachable_since = now
        if now < self._next_address_search or (
            self._address_search is not None and not self._address_search.done()
        ):
            return
        elapsed = now - self._unreachable_since
        self._next_address_search = now + next(
            interval for limit, interval in ADDRESS_SEARCH_INTERVALS if elapsed < limit
        )
        self._address_search = self.config_entry.async_create_background_task(
            self.hass, self._async_search_address(), f"{DOMAIN} address search",
        )

    async def _async_search_address(self) -> None:
        from .discovery import discover_v1
        from .protocols import ConnectionInfo, detect_models, validate_connection

        for device in await discover_v1(timeout=ADDRESS_SEARCH_TIMEOUT):
            if device.ip == self.protocol.host or not any(
                model.model_id == self.model.model_id for model in detect_models(device.name)
            ):
                continue
            info = await validate_connection(device.ip)
            if isinstance(info, ConnectionInfo) and info.serial_number == self.serial_number:
                _LOGGER.info(
                    "%s answers at %s instead of %s",
                    self.device_name, device.ip, self.protocol.host,
                )
                self.async_found_at(device.ip)
                return

    def get_status(self) -> XtoolStatus:
        if self.data is None or self.data.status is None:
            return XtoolStatus.UNKNOWN
        return self.data.status

    # Re-run ``_fetch_device_info`` every N polls so a swapped laser
    # module (M116 identity blob), a swapped tool head, or a firmware
    # upgrade surfaces in HA without an integration reload. 60 polls ≈
    # 5 min at the 5 s base interval — cheap (one identity call) and
    # catches all hardware-swap cases, including the ones where the
    # WS / REST connection stayed up across the swap.
    DEVICE_INFO_REFRESH_EVERY_POLLS = 60

    def prefers_host(self, host: str) -> bool:
        """True when ``host`` is an address the laser is better reached at."""
        return False

    def _should_fetch_device_info(self) -> bool:
        """Return True when the poll loop should re-fetch identity info.

        Returns True on the very first poll (before identity was ever
        fetched) and every ``DEVICE_INFO_REFRESH_EVERY_POLLS`` polls
        after. Bumps the counter on every skipped poll and resets it
        when a re-fetch fires — callers should invoke this exactly
        once per poll cycle and dispatch to ``_fetch_device_info``
        when it returns True.
        """
        if not self._device_info_fetched:
            return True
        if (
            self._device_info_refresh_counter
            >= self.DEVICE_INFO_REFRESH_EVERY_POLLS
        ):
            self._device_info_refresh_counter = 0
            return True
        self._device_info_refresh_counter += 1
        return False

    # --- Polling (per-family override required by HA) -----------------------

    async def _async_update_data(self) -> XtoolDeviceState:
        if self.power_switch_is_off:
            # No power: the laser is not asked (each try would only time out)
            if self.protocol.connected:
                await self.protocol.disconnect()
            state = dataclass_replace(self.data) if self.data else XtoolDeviceState()
            state.available = False
            return state
        return await self._async_poll()

    async def _async_poll(self) -> XtoolDeviceState:
        """Read the laser's state (each family's own)."""
        raise NotImplementedError(
            f"{type(self).__name__} must implement _async_poll"
        )

    # --- Entity factories (overridden per family) ---------------------------

    def build_switches(self) -> list["SwitchEntity"]:
        return []

    def build_numbers(self) -> list["NumberEntity"]:
        return []

    def build_buttons(self) -> list["ButtonEntity"]:
        return []

    def build_sensors(self) -> list["SensorEntity"]:
        return []

    def build_binary_sensors(self) -> list["BinarySensorEntity"]:
        return []

    def build_lights(self) -> list["LightEntity"]:
        return []

    def build_cameras(self) -> list["Camera"]:
        return []

    def build_images(self) -> list["ImageEntity"]:
        return []

    def build_fans(self) -> list["FanEntity"]:
        return []

    def build_locks(self) -> list["LockEntity"]:
        return []

    def build_selects(self) -> list["SelectEntity"]:
        return []

    def build_updates(self) -> list["UpdateEntity"]:
        return []

    def build_events(self) -> list["EventEntity"]:
        return []

    # --- BT accessory polling ----------------------------------------------

    async def _poll_accessories(self, state: XtoolDeviceState) -> None:
        """Refresh ``state.connected_accessories`` from the device.

        Calls the protocol's ``passthrough`` (or ``parts_control``)
        helper with ``M9098`` to enumerate connected accessories per
        the dongle, then per-type ``info_mcode`` to refresh state.
        Gated on ``model.has_bt_accessories``; protocols without the
        passthrough helper silently no-op.
        """
        if not self.model.has_bt_accessories:
            return
        proto = self.protocol
        passthrough = (
            getattr(proto, "parts_control", None)
            or getattr(proto, "passthrough", None)
        )
        if passthrough is None:
            return
        try:
            from .protocols.accessories import (
                ACCESSORY_DEFINITIONS,
                get_definition,
                parse_connected_list,
            )
            from .protocols.accessories.base import (
                MCODE_DONGLE_CONNECTED_LIST,
            )
        except Exception as err:
            _LOGGER.debug("Accessory imports failed: %s", err)
            return
        # Use the Dongle prefix for the M9098 enumeration call — the
        # dongle is the BT bridge, every paired accessory hangs off it.
        dongle = ACCESSORY_DEFINITIONS["Dongle"]
        try:
            reply = await passthrough(
                MCODE_DONGLE_CONNECTED_LIST, dongle.prefix,
            )
        except Exception as err:
            _LOGGER.debug("Accessory M9098 poll failed: %s", err)
            return
        _LOGGER.debug("Accessory M9098 reply: %r", reply)
        if not isinstance(reply, str) or not reply:
            state.connected_accessories = {}
            return
        rows = parse_connected_list(reply)
        _LOGGER.debug(
            "Accessory M9098 parsed %d row(s): %r", len(rows), rows,
        )
        new_state: dict[str, AccessoryState] = {}
        loop_now = asyncio.get_event_loop().time()
        for row in rows:
            # A paired accessory that is off: nothing to read (its row
            # stays in the list, with status 0)
            if row.get("status") == 0 and row.get("csv"):
                continue
            type_id = _resolve_type_id(row)
            if type_id is None:
                _LOGGER.debug(
                    "Accessory row skipped — unknown type id "
                    "type_id_raw=%r row=%r",
                    row.get("type_id_raw"), row,
                )
                continue
            definition = get_definition(type_id)
            if definition is None:
                _LOGGER.debug(
                    "Accessory %s skipped — no AccessoryDefinition "
                    "registered (raw=%r)", type_id, row,
                )
                continue
            mac_sn = str(row.get("sn") or row.get("type_id_raw") or "unknown")
            fields: dict[str, Any] = {}
            info_reply = None
            if definition.info_mcode:
                try:
                    info_reply = await passthrough(
                        definition.info_mcode, definition.prefix,
                    )
                except Exception as err:
                    _LOGGER.debug(
                        "Accessory %s %s poll failed: %s",
                        type_id, definition.info_mcode, err,
                    )
                    info_reply = None
                _LOGGER.debug(
                    "Accessory %s %s reply: %r",
                    type_id, definition.info_mcode, info_reply,
                )
                if isinstance(info_reply, str) and info_reply:
                    try:
                        fields = definition.parse_info(info_reply)
                    except Exception as err:
                        _LOGGER.debug(
                            "Accessory %s parse failed: %s — raw=%r",
                            type_id, err, info_reply,
                        )
            # Prefer the firmware-reported product SN (from the
            # ``info_mcode`` reply, e.g. ``M9082 E:"<sn>"``) over the
            # BT MAC that ``M9098`` emits. MAC contains colons that
            # break HA's entity-id format, and the product SN is
            # what's printed on the accessory's label — far better
            # UX. Fall back to MAC when the info-mcode poll didn't
            # yield an SN (e.g. older DuctFanV1 without that field).
            product_sn = str(fields.get("sn") or "").strip()
            if product_sn:
                self._accessory_serials[mac_sn] = product_sn
            elif definition.info_mcode and not info_reply:
                # No reply (often right after power on): keyed by the MAC
                # here, it would get a second device and a second set of
                # entities. Keep it under its serial number, or leave it
                # out until its info answers.
                product_sn = self._accessory_serials.get(mac_sn, "")
                prior = (state.connected_accessories or {}).get(f"{type_id}:{product_sn}")
                if prior is None:
                    _LOGGER.debug(
                        "Accessory %s (mac=%s) left out until %s answers",
                        type_id, mac_sn, definition.info_mcode,
                    )
                    continue
                fields = dict(prior.fields)
            sn = product_sn or mac_sn
            key = f"{type_id}:{sn}"
            # Carry forward fields the poll reply cannot populate but
            # push events and HA writes cache: DuctFanV3's Auto preset
            # (``auto_submode``), Auto gear (``auto_gear``) and job flag
            # (``job_active``) are not in the M9082 reply. Without this,
            # every poll would wipe them.
            prior = (state.connected_accessories or {}).get(key)
            if prior is not None:
                for sticky in ("auto_submode", "auto_gear", "job_active"):
                    if sticky not in fields and sticky in prior.fields:
                        fields[sticky] = prior.fields[sticky]
            _LOGGER.debug(
                "Accessory %s detected: sn=%s (mac=%s) fields=%r",
                type_id, sn, mac_sn, fields,
            )
            new_state[key] = AccessoryState(
                type_id=type_id, sn=sn, fields=fields,
                last_seen=loop_now,
            )
        state.connected_accessories = new_state

    # --- BT accessory dynamic-add hooks ------------------------------------

    def register_platform_add(
        self, platform: str, callback: "AddEntitiesCallback",
    ) -> None:
        """Stash a platform's ``async_add_entities`` for runtime reuse.

        Called from each top-level ``<platform>.py`` setup_entry in
        addition to its existing one-shot call. The accessory layer
        invokes the stored callback whenever a newly-paired BT
        accessory needs entities added without a config-entry
        reload.
        """
        self._platform_callbacks[platform] = callback

    def add_entities(self, platform: str, entities: list[Any]) -> None:
        """Add entities to a platform that has already been set up."""
        self._platform_callbacks[platform](entities)

    def initial_accessory_entities(self, platform: str) -> list[Any]:
        """Return accessory entities already present in
        ``connected_accessories`` for one platform.

        Called from each platform's ``async_setup_entry`` so the
        first batch of entities is added in the same call as the
        platform's regular entities. The dispatcher
        (:meth:`_dispatch_new_accessories`) handles every accessory
        that pairs **after** setup; this helper covers the ones
        that were already paired when ``async_config_entry_first_refresh``
        ran. Keys are marked known so the dispatcher doesn't
        duplicate them.
        """
        if not self.data or not self.data.connected_accessories:
            return []
        try:
            from .protocols.accessories.entities import (
                build_accessory_entities,
            )
        except Exception as err:
            _LOGGER.debug("Accessory entity import failed: %s", err)
            return []
        out: list[Any] = []
        for key, acc in self.data.connected_accessories.items():
            entities = build_accessory_entities(self, acc)
            for entity in entities:
                if getattr(entity, "_xtool_platform", None) == platform:
                    out.append(entity)
            self._known_accessory_keys.add(key)
        _LOGGER.debug(
            "Accessory initial %s entities: %d",
            platform, len(out),
        )
        return out

    def _dispatch_new_accessories(self) -> None:
        """Build entities for every connected accessory we haven't
        seen yet this session and dispatch them per platform.

        Idempotent — accessories whose unique-id key is already in
        ``_known_accessory_keys`` are skipped. Accessories that
        disconnect simply leave their entities registered with
        ``available=False``; they re-populate on reconnect because
        the same unique-id key is hit again.
        """
        if not self.data or not self.data.connected_accessories:
            return
        # Sweep stale MAC-keyed accessory devices left over from the
        # v2.5.7 unique-id swap (BT MAC → firmware product SN). Runs
        # on every dispatch but is set-difference idempotent — a
        # no-op once the registry is clean.
        self._cleanup_orphan_accessory_devices()
        try:
            from .protocols.accessories.entities import (
                build_accessory_entities,
            )
        except Exception as err:
            _LOGGER.debug(
                "Accessory entity import failed: %s", err,
            )
            return
        new_per_platform: dict[str, list[Any]] = {}
        for key, acc in self.data.connected_accessories.items():
            if key in self._known_accessory_keys:
                continue
            entities = build_accessory_entities(self, acc)
            if not entities:
                self._known_accessory_keys.add(key)
                continue
            for entity in entities:
                platform = getattr(entity, "_xtool_platform", None)
                if platform is None:
                    continue
                new_per_platform.setdefault(platform, []).append(entity)
            self._known_accessory_keys.add(key)
        for platform, items in new_per_platform.items():
            cb = self._platform_callbacks.get(platform)
            if cb is None:
                _LOGGER.debug(
                    "Accessory %s: no %s platform callback registered",
                    items, platform,
                )
                continue
            _LOGGER.debug(
                "Accessory dispatch: adding %d new %s entities",
                len(items), platform,
            )
            cb(items)

    def _cleanup_orphan_accessory_devices(self) -> None:
        """Remove HA device-registry entries for accessories that were
        keyed by BT MAC before v2.5.7's swap to firmware product SN.

        On upgrade the old MAC-keyed device entries persist alongside
        the new SN-keyed ones — e.g. one IF2 with the full entity
        set (SN-keyed, live) and a phantom IF2 with the leftover
        ``time_the_inline_fan_continues_to_work_2`` / firmware
        entities (MAC-keyed, orphan). Detected by a MAC-shaped tail
        on the device identifier — if that key isn't in the live
        ``connected_accessories`` map, the device is removed.
        Idempotent: once cleared the regex never matches again.
        """
        import re
        from homeassistant.helpers import device_registry as dr

        if not self.data or not self.serial_number:
            return
        live_keys: set[str] = set(self.data.connected_accessories or {})
        laser_sid = self.serial_number
        dev_reg = dr.async_get(self.hass)
        mac_tail = re.compile(
            r":[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$"
        )
        entry = getattr(self, "config_entry", None)
        if entry is None:
            return
        # Only this laser's devices. ``dev_reg.devices`` as a mapping is
        # deprecated (Home Assistant 2026.11). A copy, because
        # async_remove_device changes the registry.
        for device in list(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)):
            for ident in device.identifiers:
                # Defensive: third-party integrations occasionally
                # register 3-tuple identifiers; unpack-by-index keeps
                # the sweep narrow and skips anything that isn't a
                # 2-tuple under our DOMAIN.
                if not isinstance(ident, tuple) or len(ident) != 2:
                    continue
                domain, identifier = ident
                if domain != DOMAIN or not isinstance(identifier, str):
                    continue
                prefix = f"{laser_sid}:"
                if not identifier.startswith(prefix):
                    continue
                if not mac_tail.search(identifier):
                    continue
                acc_key = identifier[len(prefix):]
                if acc_key in live_keys:
                    continue
                _LOGGER.info(
                    "Removing orphaned MAC-keyed accessory device %r — "
                    "superseded by SN-keyed equivalent (v2.5.7+ unique-id swap)",
                    identifier,
                )
                dev_reg.async_remove_device(device.id)
                break

    # --- Event emission -----------------------------------------------------

    def _emit_event(
        self,
        kind: str,
        event_type: str,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        """Dispatch an event to every ``XtoolEvent`` entity bound to
        this device.

        Per-family coordinators call this from their poll loop (job /
        error transitions detected from Status edges) or from a
        protocol push-event drain (e.g. V2 button presses). Status →
        event mapping is intentionally left to the family because the
        meaningful transitions differ — S1's M222 codes, REST's
        ``/cnc/status``, V2's ``P_*`` enum each have their own set of
        intermediate states that don't all map 1:1 to the universal
        ``XtoolStatus`` enum.
        """
        async_dispatcher_send(
            self.hass,
            f"xtool_event_{self.serial_number}",
            kind, event_type, attributes or {},
        )
