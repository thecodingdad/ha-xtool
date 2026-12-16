"""Base entity for xTool integration."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import RestoreSensor
from homeassistant.core import callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import XtoolCoordinator

_MODEL_SLUG_RE = re.compile(r"[^a-z0-9]")


def device_info_kwargs(info: DeviceInfo | Mapping[str, Any]) -> dict[str, Any]:
    """The fields a device info sets, as keyword arguments.

    Home Assistant 2026.12 made ``DeviceInfo`` a dataclass: unpacking it
    with ``**`` logs a deprecation warning there and stops working in
    2027.12. Before that it was a TypedDict, a plain dict at runtime,
    which has no ``as_dict()``.
    """
    as_dict = getattr(info, "as_dict", None)
    return as_dict() if callable(as_dict) else dict(info)


def _platform_domain(entity: object) -> str:
    """The domain of the Home Assistant entity class an entity implements.

    Read from the class hierarchy, so no entity component is imported
    before Home Assistant has loaded it.
    """
    for cls in type(entity).__mro__:
        parts = cls.__module__.split(".")
        if len(parts) > 2 and parts[:2] == ["homeassistant", "components"]:
            return parts[2]
    raise TypeError(f"{type(entity).__name__} is not a Home Assistant entity")


class XtoolEntity(CoordinatorEntity[XtoolCoordinator]):
    """Base entity for xTool devices.

    ``has_entity_name`` stays **on** so HA resolves the localized
    display name via ``translation_key`` (German UI keeps its
    "Auftragszeit" etc. labels). The entity ID does not follow the
    name: :meth:`_set_unique_id` gives it the serial-prefixed shape.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)

    def _set_unique_id(self, key: str) -> None:
        """Set ``unique_id`` and the serial-prefixed entity ID.

        ``unique_id`` keeps the long-standing ``{serial}_{key}`` shape
        so existing registry entries continue to match. The entity ID
        ``<platform>.xtool_<model>_<serial>_<key>`` is what Home
        Assistant registers a new entity under; Home Assistant takes it
        only from ``entity_id`` (it derives ``suggested_object_id`` from
        the translated name, so new entities got language-dependent IDs).
        An entity already in the registry keeps the ID it has there.
        """
        sid = self.coordinator.serial_number
        model_slug = _MODEL_SLUG_RE.sub(
            "", self.coordinator.model.model_id.lower()
        )
        self._attr_unique_id = f"{sid}_{key}"
        object_id = slugify(f"xtool_{model_slug}_{sid}_{key}")
        self.entity_id = f"{_platform_domain(self)}.{object_id}"

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        connections: set[tuple[str, str]] = set()
        if self.coordinator.mac_address:
            connections.add((CONNECTION_NETWORK_MAC, self.coordinator.mac_address))
        for mac in self.coordinator.other_mac_addresses:
            connections.add((CONNECTION_NETWORK_MAC, mac))
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.serial_number)},
            connections=connections,
            name=self.coordinator.device_name,
            manufacturer="xTool",
            model=self.coordinator.model.name,
            # The product part of the SKU the laser reports (the rest is
            # per unit), e.g. "P0101000393" for one F2 Ultra UV variant,
            # with "(EU)" for the EU units (they have Access control)
            model_id=(
                f"{self.coordinator.sku[:11]} (EU)" if self.coordinator.eu_unit
                else self.coordinator.sku[:11]
            ) or self.coordinator.model_variant or None,
            serial_number=self.coordinator.serial_number,
            sw_version=self.coordinator.firmware_version,
            hw_version=self.coordinator._hardware_version or None,
        )

    @property
    def available(self) -> bool:
        """Return True if entity is available.

        If a power switch is configured and off, entities are unavailable
        (the device is intentionally powered down).
        """
        if self.coordinator.power_switch_is_off:
            return False
        return super().available and (
            self.coordinator.data is not None and self.coordinator.data.available
        )


# Totals the laser counts over its life (translation keys). Their last
# value stays shown while the laser is off or cannot be reached, so
# their history has no gaps; every other reading is unavailable then.
LIFETIME_TOTAL_KEYS = frozenset({"working_time", "session_count", "standby_time", "tool_runtime"})


class XtoolReadOnlyEntity(XtoolEntity):
    """Base for read-only entities (sensor, binary_sensor).

    Like every entity they are unavailable while the laser is off or
    cannot be reached: a reading that cannot be read is not shown as
    current. Only the lifetime totals (``LIFETIME_TOTAL_KEYS``) keep
    their last value, also across a Home Assistant restart.
    """

    @property
    def available(self) -> bool:
        if self.translation_key not in LIFETIME_TOTAL_KEYS:
            return super().available
        if self.coordinator.data is not None:
            return True
        # Before the first poll: the value restored from the last run
        return self._has_restored_value()

    def _has_restored_value(self) -> bool:
        return False


class _RestoreMixin:
    """Shared bookkeeping for the two restoring base classes below."""

    _seen_live_data: bool = False

    @callback
    def _handle_coordinator_update(self) -> None:
        # First poll after HA start that actually carries a populated
        # state — switch to the live value and stop returning the
        # restored cache.
        if (
            not self._seen_live_data
            and self.coordinator.data is not None
            and getattr(self.coordinator.data, "available", False)
        ):
            self._seen_live_data = True
        super()._handle_coordinator_update()


class XtoolRestoringSensor(_RestoreMixin, XtoolReadOnlyEntity, RestoreSensor):
    """Sensor base — replays the last persisted ``native_value`` on
    HA restart until the coordinator gets its first successful poll.

    Subclasses compute the live value as usual and call
    :meth:`_value_or_restored` instead of returning it directly.
    """

    _restored_native_value: StateType | date | datetime | Decimal | None = None
    _restored_native_unit: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None:
            self._restored_native_value = last.native_value
            self._restored_native_unit = last.native_unit_of_measurement

    def _has_restored_value(self) -> bool:
        return self._restored_native_value is not None

    def _value_or_restored(
        self,
        live: StateType | date | datetime | Decimal | None,
    ) -> StateType | date | datetime | Decimal | None:
        if self._seen_live_data:
            return live
        if live is not None:
            return live
        return self._restored_native_value


class XtoolRestoringBinarySensor(_RestoreMixin, XtoolReadOnlyEntity, RestoreEntity):
    """Binary-sensor base — replays last ``on`` / ``off`` on HA restart."""

    _restored_is_on: bool | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self._restored_is_on = last.state == "on"

    def _has_restored_value(self) -> bool:
        return self._restored_is_on is not None

    def _is_on_or_restored(self, live: bool | None) -> bool | None:
        if self._seen_live_data:
            return live
        if live is not None:
            return live
        return self._restored_is_on
