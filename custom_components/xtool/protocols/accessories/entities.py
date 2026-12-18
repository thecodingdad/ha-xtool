"""HA entities for BT-paired accessories.

One generic entity class per HA platform, parameterised by the
:class:`AccessoryEntitySpec` declarations in :mod:`definitions`.
The accessory layer generates entities lazily (only for currently-
connected accessories) and the coordinator wires them in via
:meth:`XtoolCoordinator._dispatch_new_accessories` whenever a new
accessory pair lands.

Every accessory entity:

- Sits under a **child device** in the HA device registry
  (``identifiers={(DOMAIN, "<laser_serial>:<type>:<acc_serial>")}``,
  ``via_device_id=<laser device registry id>``) so the laser device
  groups its accessories visually.
- Reports ``available=False`` whenever the accessory is no longer
  in ``state.connected_accessories`` — entities aren't deleted so
  reconnects re-populate without registry churn.
- Carries the ``_xtool_platform`` attribute the coordinator's
  dispatcher uses for per-platform routing.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.components.event import EventEntity
from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.components.number import NumberEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory

from ...const import DOMAIN
from ...coordinator import XtoolCoordinator
from ...entity import XtoolEntity, XtoolReadOnlyEntity
from ...firmware import (
    FirmwareUpdateInfo,
    check_accessory_firmware_update,
    download_firmware,
)
from ..base import AccessoryState
from . import get_definition
from .base import (
    LASER_HOST_MCODES,
    AccessoryDefinition,
    AccessoryEntitySpec,
)

_LOGGER = logging.getLogger(__name__)


def _via_device_info(coordinator: XtoolCoordinator) -> dict[str, Any]:
    """Link accessories to the laser across supported HA registry versions.

    Keyword arguments for ``DeviceInfo(...)``, not a ``DeviceInfo``:
    since Home Assistant 2026.12 a ``DeviceInfo`` is a dataclass and
    unpacking one with ``**`` is deprecated.
    """
    if "via_device_id" in DeviceInfo.__annotations__:
        return {"via_device_id": coordinator.laser_device_id}
    # Home Assistant before 2026.8 only accepts the identifier tuple.
    return {"via_device": (DOMAIN, coordinator.serial_number)}


def _firmware_version(state: AccessoryState | None) -> str | None:
    """The accessory's firmware version from its info reply, for the device page."""
    if state is None or not state.fields:
        return None
    version = state.fields.get("version")
    return str(version) if version else None


def _entity_category(value: str | None) -> EntityCategory | None:
    if value == "diagnostic":
        return EntityCategory.DIAGNOSTIC
    if value == "config":
        return EntityCategory.CONFIG
    return None


class _AccessoryEntity(XtoolEntity):
    """Common base for every accessory entity.

    Each accessory becomes its own HA child device hanging off
    the laser (``via_device``). Entity-id naming reuses the
    laser's ``xtool_{model_slug}_{serial}_*`` prefix so accessory
    entities sort alongside the laser's own in HA's UI (set by
    ``XtoolEntity._set_unique_id``, not composed from the device name).
    """

    # ``has_entity_name = True`` so HA resolves the localised
    # display name via ``_attr_translation_key`` — the laser-side
    # ``XtoolEntity`` does the same.
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        definition: AccessoryDefinition,
        sn: str,
        spec: AccessoryEntitySpec,
    ) -> None:
        super().__init__(coordinator)
        self._definition = definition
        self._sn = sn
        self._spec = spec
        self._accessory_key = f"{definition.type_id}:{sn}"
        translation_key = spec.translation_key or (
            f"accessory_{definition.type_id.lower()}_{spec.key}"
        )
        self._attr_translation_key = translation_key
        # MAC-shaped SNs contain colons which HA's entity_id format
        # disallows — sanitise before composing the unique-id suffix
        # so the registered entity_id is valid. (Issue #4 v2.5.4
        # retest: IF2's ``38:36:0C:01:C1:96`` MAC broke migration.)
        sn_slug = sn.replace(":", "_").replace(" ", "_")
        unique_suffix = (
            f"accessory_{definition.type_id.lower()}_{sn_slug}_{spec.key}"
        )
        self._set_unique_id(unique_suffix)
        if spec.icon is not None:
            self._attr_icon = spec.icon
        self._attr_entity_category = _entity_category(spec.entity_category)

    @property
    def device_info(self) -> DeviceInfo:
        laser_sid = self.coordinator.serial_number
        # Slot-based SN ("slot0", "slot2") is a synthetic
        # discriminator the M1098 path uses to keep the
        # accessory's unique-id stable across reconnects. It's
        # not a real serial — hide it from the human-facing
        # device label.
        is_synthetic_sn = (
            not self._sn or self._sn.startswith("slot")
        )
        # Prefer the firmware-reported product serial (from the
        # M9082 / M9033 / M9097 info-reply's ``E:"<sn>"`` token)
        # over the M9098 dongle-walk key, which is the BT MAC for
        # most accessories. Falls back to the dongle-walk key
        # when the info reply hasn't filled the ``sn`` field yet.
        state = self._state
        product_sn: str | None = None
        if state is not None:
            raw = state.fields.get("sn") if state.fields else None
            if isinstance(raw, str) and raw:
                product_sn = raw
        serial_for_info: str | None = (
            product_sn if is_synthetic_sn
            else product_sn or self._sn
        )
        return DeviceInfo(
            identifiers={(DOMAIN, f"{laser_sid}:{self._accessory_key}")},
            **_via_device_info(self.coordinator),
            name=self._definition.friendly_name,
            manufacturer="xTool",
            model=self._definition.friendly_name,
            serial_number=serial_for_info,
            sw_version=_firmware_version(state),
        )

    @property
    def _state(self) -> AccessoryState | None:
        data = self.coordinator.data
        if data is None:
            return None
        return data.connected_accessories.get(self._accessory_key)

    @property
    def available(self) -> bool:
        return super().available and self._state is not None

    def _field(self) -> Any:
        s = self._state
        if s is None or self._spec.field is None:
            return None
        return s.fields.get(self._spec.field)


class _AccessoryReadOnlyEntity(_AccessoryEntity):
    """Base for accessory sensor + binary-sensor entities.

    Unavailable, like the accessory's controls, while the laser is off
    or cannot be reached (the accessory is read through the laser), or
    while the accessory is not paired.
    """


class _AccessorySensor(_AccessoryReadOnlyEntity, SensorEntity):
    _xtool_platform = "sensor"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self._spec.unit:
            self._attr_native_unit_of_measurement = self._spec.unit
        if self._spec.device_class:
            self._attr_device_class = self._spec.device_class

    @property
    def native_value(self) -> Any:
        return self._field()


class _AccessoryBinarySensor(_AccessoryReadOnlyEntity, BinarySensorEntity):
    _xtool_platform = "binary_sensor"

    @property
    def is_on(self) -> bool | None:
        v = self._field()
        if v is None:
            return None
        return bool(v)


async def _dispatch_write(entity: _AccessoryEntity, value: Any) -> None:
    """Send the entity's interaction through the right transport.

    ``write_action`` (if set) wins — invoked with
    ``(coordinator, value)`` and expected to do the right thing
    for the laser family (V2 peripheral API, REST cmd, etc.).
    Falls back to ``write_mcode`` routing via M-code transport
    when the spec carries one but no explicit action.
    """
    spec = entity._spec
    if spec.write_action is not None:
        send = spec.write_action(entity.coordinator, value)
    elif spec.write_mcode is not None:
        write = spec.write_mcode
        send = _passthrough_write(entity, write(value) if callable(write) else write)
    else:
        return
    # The value shows at once: a write over Bluetooth can take seconds,
    # and the accessory reports it only at the next poll
    values = {spec.field: value} if spec.field is not None and value is not None else {}
    try:
        await entity.coordinator.async_write(values, send, accessory=entity._accessory_key)
    except Exception as err:
        _LOGGER.debug(
            "Accessory %s write failed: %s", entity._accessory_key, err,
        )


# IF2 2.0 alert bits (M9064 push ``S``) and their event types.
ALERT_EVENTS: tuple[tuple[int, str], ...] = (
    (1, "fan_stall"),
    (2, "cleaning_needed"),
)


class _AccessoryAlertEvent(_AccessoryReadOnlyEntity, EventEntity):
    """Fires when the accessory raises an alert.

    The IF2 2.0 reports its alerts as bits in the ``S`` token of the
    M9064 push (1 = fan stall, 2 = cleaning needed), as Studio reads
    them. An event fires when a bit turns on. The alerts present when
    Home Assistant first sees the accessory are not fired, so a restart
    does not repeat them.
    """

    _xtool_platform = "event"
    _attr_event_types = [name for _, name in ALERT_EVENTS]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._last_alert: int | None = None

    def _alert(self) -> int | None:
        s = self._state
        value = s.fields.get("alert") if s is not None and s.fields else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._last_alert = self._alert()

    def _handle_coordinator_update(self) -> None:
        alert = self._alert()
        if alert is not None:
            previous = self._last_alert
            self._last_alert = alert
            if previous is not None:
                for bit, name in ALERT_EVENTS:
                    if alert & bit and not previous & bit:
                        self._trigger_event(name)
        super()._handle_coordinator_update()


class _AccessorySwitch(_AccessoryEntity, SwitchEntity):
    _xtool_platform = "switch"

    @property
    def is_on(self) -> bool | None:
        v = self._field()
        if v is None:
            return None
        return bool(v)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await _dispatch_write(self, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await _dispatch_write(self, False)


class _AccessorySelect(_AccessoryEntity, SelectEntity):
    _xtool_platform = "select"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._attr_options = list(self._spec.options)

    @property
    def current_option(self) -> str | None:
        v = self._field()
        return None if v is None else str(v)

    async def async_select_option(self, option: str) -> None:
        await _dispatch_write(self, option)


class _AccessoryFan(_AccessoryEntity, FanEntity):
    """HA fan entity for the IF2 2.0 (``DuctFanV3``).

    One entity covers the whole fan control, as Studio's panel does:

    - off is Manual Off,
    - percentage 25/50/75/100 is Manual gear 1-4,
    - the presets are Studio's Auto modes (regular and quiet).

    In Auto the IF2 spins only from job start until the post-run time
    ends. The entity is on only then, at the gear the IF2 reports, and
    off while Auto is idle; the preset stays shown either way. Turning
    the fan on or off, or setting a speed, is a Manual command and
    leaves Auto. Writes use the IF2 2.0 command shape (see
    ``duct_fan.fan_v3_manual_mcode``) and update the cached state the
    same way the push parser would, so the entity reacts at once.
    """

    _xtool_platform = "fan"
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    _attr_speed_count = 4

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from .duct_fan import FANV3_PRESETS

        self._attr_preset_modes = list(FANV3_PRESETS)
        # What ``turn_on`` without arguments restores in Manual: the
        # last gear the fan was seen spinning at, in Manual or in Auto.
        # Gear 4 until one is seen.
        self._last_gear: int = 4

    def _fields(self) -> dict[str, Any] | None:
        state = self._state
        return state.fields if state is not None else None

    def _mode(self) -> int | None:
        f = self._fields()
        return None if f is None else f.get("mode_class")

    def _spinning_gear(self) -> int | None:
        """Gear the fan spins at now: 0 when stopped, None when unknown."""
        from .duct_fan import FANV3_AUTO, FANV3_MANUAL, FANV3_OFF

        f = self._fields()
        mode = self._mode()
        if f is None or mode is None:
            return None
        if mode == FANV3_OFF:
            return 0
        if mode == FANV3_MANUAL:
            gear = f.get("current_gear")
            return gear if isinstance(gear, int) and 1 <= gear <= 4 else None
        if mode == FANV3_AUTO:
            if not f.get("job_active"):
                return 0
            gear = f.get("auto_gear")
            return gear if isinstance(gear, int) and 0 <= gear <= 4 else None
        return None

    @property
    def is_on(self) -> bool | None:
        gear = self._spinning_gear()
        return None if gear is None else gear > 0

    @property
    def percentage(self) -> int | None:
        gear = self._spinning_gear()
        return None if gear is None else gear * 25

    @property
    def preset_mode(self) -> str | None:
        from .duct_fan import FANV3_AUTO, FANV3_PRESET_REGULAR

        f = self._fields()
        if f is None or self._mode() != FANV3_AUTO:
            return None
        preset = f.get("auto_submode")
        if preset in self._attr_preset_modes:
            return str(preset)
        # Auto set before any gear was seen (for example from Studio
        # while HA was not running) shows as the regular preset.
        return FANV3_PRESET_REGULAR

    def _handle_coordinator_update(self) -> None:
        gear = self._spinning_gear()
        if gear:
            self._last_gear = gear
        super()._handle_coordinator_update()

    async def _write(self, mcode: str, **values: Any) -> None:
        """Send the command, showing the values it sets at once."""
        await self.coordinator.async_write(
            values, _passthrough_write(self, mcode), accessory=self._accessory_key,
        )

    async def _set_gear(self, gear: int) -> None:
        from .duct_fan import FANV3_MANUAL, FANV3_OFF, fan_v3_manual_mcode

        gear = max(0, min(4, gear))
        if gear:
            self._last_gear = gear
            await self._write(fan_v3_manual_mcode(gear), mode_class=FANV3_MANUAL, current_gear=gear)
        else:
            await self._write(fan_v3_manual_mcode(gear), mode_class=FANV3_OFF, current_gear=0)

    async def async_set_percentage(self, percentage: int) -> None:
        await self._set_gear(int(round(percentage / 25)))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        from .duct_fan import FANV3_AUTO, FANV3_AUTO_GEAR, fan_v3_auto_mcode

        mcode = fan_v3_auto_mcode(preset_mode)
        if mcode is None:
            raise HomeAssistantError(f"Unknown preset mode {preset_mode}")
        await self._write(
            mcode,
            mode_class=FANV3_AUTO,
            auto_gear=FANV3_AUTO_GEAR[preset_mode],
            auto_submode=preset_mode,
        )

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        elif percentage is not None:
            await self.async_set_percentage(percentage)
        else:
            await self._set_gear(self._last_gear or 4)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_gear(0)


class _AccessoryNumber(_AccessoryEntity, NumberEntity):
    _xtool_platform = "number"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self._spec.min_value is not None:
            self._attr_native_min_value = self._spec.min_value
        if self._spec.max_value is not None:
            self._attr_native_max_value = self._spec.max_value
        if self._spec.step is not None:
            self._attr_native_step = self._spec.step
        if self._spec.unit:
            self._attr_native_unit_of_measurement = self._spec.unit

    @property
    def native_value(self) -> float | None:
        v = self._field()
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        await _dispatch_write(self, value)


class _AccessoryButton(_AccessoryEntity, ButtonEntity):
    _xtool_platform = "button"

    async def async_press(self) -> None:
        await _dispatch_write(self, None)


class _AccessoryUpdate(XtoolEntity, UpdateEntity):
    """Firmware-update entity for one BT/wired accessory.

    Not driven by an :class:`AccessoryEntitySpec` — the update
    entity is auto-built for every accessory whose definition
    carries a non-empty ``firmware_content_id``. Cloud-side state
    (latest version + release notes) is fetched on demand via the
    same single-package endpoint the laser firmware-update uses.

    Install action is gated by ``coordinator.enable_firmware_updates``;
    when disabled the entity stays in "read-only" mode (release
    notes + latest version visible, but no install).
    """

    _xtool_platform = "update"
    # ``has_entity_name = True`` lets HA resolve the display name
    # via ``_attr_translation_key`` — same pattern the rest of the
    # integration uses.
    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        definition: AccessoryDefinition,
        sn: str,
    ) -> None:
        super().__init__(coordinator)
        self._definition = definition
        self._sn = sn
        self._accessory_key = f"{definition.type_id}:{sn}"
        self._attr_translation_key = (
            f"accessory_{definition.type_id.lower()}_firmware"
        )
        sn_slug = sn.replace(":", "_").replace(" ", "_")
        self._set_unique_id(
            f"accessory_{definition.type_id.lower()}_{sn_slug}_firmware"
        )
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

        self._update_info: FirmwareUpdateInfo | None = None
        self._latest_notes: str | None = None
        self._last_check: float = 0.0
        self._checked_once = False
        self._attr_in_progress: int | bool = False

        features = UpdateEntityFeature.RELEASE_NOTES
        if coordinator.enable_firmware_updates:
            features |= UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
        self._attr_supported_features = features

    @property
    def device_info(self) -> DeviceInfo:
        laser_sid = self.coordinator.serial_number
        is_synthetic_sn = not self._sn or self._sn.startswith("slot")
        state = self._state
        product_sn: str | None = None
        if state is not None:
            raw = state.fields.get("sn") if state.fields else None
            if isinstance(raw, str) and raw:
                product_sn = raw
        serial_for_info: str | None = (
            product_sn if is_synthetic_sn
            else product_sn or self._sn
        )
        return DeviceInfo(
            identifiers={(DOMAIN, f"{laser_sid}:{self._accessory_key}")},
            **_via_device_info(self.coordinator),
            name=self._definition.friendly_name,
            manufacturer="xTool",
            model=self._definition.friendly_name,
            serial_number=serial_for_info,
            sw_version=_firmware_version(state),
        )

    @property
    def _state(self) -> AccessoryState | None:
        data = self.coordinator.data
        if data is None:
            return None
        return data.connected_accessories.get(self._accessory_key)

    @property
    def available(self) -> bool:
        # Update entity stays available across laser-side outages so
        # the cloud release-notes / latest-version probe keeps
        # running. Only the accessory still being paired matters; the
        # install action is gated separately in ``async_install``.
        return self.coordinator.data is not None and self._state is not None

    @property
    def installed_version(self) -> str | None:
        s = self._state
        if s is None:
            return None
        version = s.fields.get("version")
        return str(version) if version else None

    @property
    def latest_version(self) -> str | None:
        if self._update_info:
            return self._update_info.latest_version
        return self.installed_version

    def release_notes(self) -> str | None:
        if self._update_info:
            return self._update_info.release_summary
        return self._latest_notes

    @property
    def release_summary(self) -> str | None:
        notes = (
            self._update_info.release_summary
            if self._update_info
            else self._latest_notes
        )
        if not notes:
            return None
        return notes[:255]

    async def async_added_to_hass(self) -> None:
        """Kick off the first cloud probe as soon as the accessory is live."""
        await super().async_added_to_hass()

        async def _check_for_update() -> None:
            if self._checked_once:
                return
            if self._state is None:
                return
            await self.async_update()
            self.async_write_ha_state()

        def _check_listener() -> None:
            self.hass.async_create_task(_check_for_update())

        self.async_on_remove(
            self.coordinator.async_add_listener(_check_listener)
        )
        if self._state is not None:
            await _check_for_update()

    async def async_update(self) -> None:
        now = time.monotonic()
        should_check = (
            not self._checked_once
            or (now - self._last_check >= self.coordinator.firmware_check_interval)
        )
        if not should_check:
            return
        if self._state is None:
            return
        current_version = self.installed_version or "0.0.0.0"
        content_id = self._definition.firmware_content_id
        if not content_id:
            return

        self._last_check = now
        self._checked_once = True

        self._update_info = await check_accessory_firmware_update(
            content_id=content_id,
            device_id=self.coordinator.serial_number,
            current_version=current_version,
        )
        if self._update_info is None:
            latest = await check_accessory_firmware_update(
                content_id=content_id,
                device_id=self.coordinator.serial_number,
                current_version=current_version,
                force_latest=True,
            )
            self._latest_notes = latest.release_summary if latest else None
        else:
            self._latest_notes = None

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        if not self.coordinator.enable_firmware_updates:
            raise HomeAssistantError(
                "Firmware updates are disabled. Enable them in the "
                "integration options."
            )
        if (
            self.coordinator.power_switch_is_off
            or self.coordinator.data is None
            or not self.coordinator.data.available
        ):
            raise HomeAssistantError(
                "Laser is offline — power it on and wait for it to "
                "reconnect before installing accessory firmware."
            )
        if not self._update_info or not self._update_info.files:
            _LOGGER.warning(
                "Accessory %s: no firmware files available to install",
                self._accessory_key,
            )
            return

        fw_file = self._update_info.files[0]
        total = max(fw_file.file_size, 1)

        def _set_progress(percent: int) -> None:
            percent = max(0, min(100, percent))
            if self._attr_in_progress != percent:
                self._attr_in_progress = percent
                self.async_write_ha_state()

        try:
            _set_progress(0)
            _LOGGER.info(
                "Accessory %s: downloading firmware %s (%d bytes)",
                self._accessory_key, fw_file.name, fw_file.file_size,
            )

            def _on_download(done: int, file_total: int) -> None:
                ref = file_total or fw_file.file_size or done
                ref = max(ref, 1)
                # 0-30 % = download
                _set_progress(int(min(done, ref) / ref * 30))

            blob = await download_firmware(
                fw_file.url,
                progress_cb=_on_download,
                expected_size=fw_file.file_size,
            )
            _set_progress(30)

            md5 = fw_file.md5 or hashlib.md5(blob).hexdigest()
            ext = fw_file.name.rsplit(".", 1)[-1] if "." in fw_file.name else "bin"
            upload_name = f"{md5}.{ext}"

            _LOGGER.info(
                "Accessory %s: uploading + flashing as %s",
                self._accessory_key, upload_name,
            )

            def _on_flash(f: float) -> None:
                # 30-100 % = upload + flash
                _set_progress(int(30 + 70 * max(0.0, min(1.0, f))))

            await self.coordinator.protocol.upload_accessory_firmware(
                accessory_type_id=self._definition.type_id,
                blob=blob,
                md5=md5,
                filename=upload_name,
                progress_cb=_on_flash,
            )

            _set_progress(100)
            _LOGGER.info(
                "Accessory %s: firmware update complete",
                self._accessory_key,
            )
            self._update_info = None
            self._checked_once = False  # Re-check after reboot

        except NotImplementedError as err:
            _LOGGER.error(
                "Accessory %s: firmware update not supported on this "
                "protocol family: %s",
                self._accessory_key, err,
            )
            raise HomeAssistantError(str(err)) from err
        except Exception as err:
            _LOGGER.error(
                "Accessory %s: firmware update failed: %s",
                self._accessory_key, err,
            )
            raise
        finally:
            self._attr_in_progress = False
            self.async_write_ha_state()


_PLATFORM_TO_CLASS: dict[str, type] = {
    "sensor": _AccessorySensor,
    "binary_sensor": _AccessoryBinarySensor,
    "switch": _AccessorySwitch,
    "select": _AccessorySelect,
    "number": _AccessoryNumber,
    "button": _AccessoryButton,
    "fan": _AccessoryFan,
    "event": _AccessoryAlertEvent,
}


async def _passthrough_write(entity: _AccessoryEntity, mcode: str) -> None:
    """Send a write-side M-code through the right transport.

    Routes laser-host M-codes (``M15`` air-assist, ``M1099``
    delay, …) through ``protocol.send_command``; everything
    else through ``parts_control`` (WS-V2) or ``passthrough``
    (REST / D-series F0F7 tunnel). Families without a tunnel
    helper (S1) fall back to ``send_command`` for every write —
    their accessory M-codes (e.g. ``M9039`` for the AP2 gear)
    ride the same M-code WS as the laser's own commands.
    ``LASER_HOST_MCODES`` lives in :mod:`accessories.base`
    alongside the rest of the BT-accessory M-code constants.
    """
    proto = entity.coordinator.protocol
    if entity.coordinator.model.has_platform_accessories:
        # The laser passes it to the accessory by its id
        await proto.accessory_command(entity._definition.platform_id, mcode)
        return
    head = mcode.split(" ", 1)[0]
    tunnel = getattr(proto, "parts_control", None) or getattr(
        proto, "passthrough", None,
    )
    if head in LASER_HOST_MCODES or tunnel is None:
        sender = getattr(proto, "send_command", None)
        if sender is None:
            _LOGGER.debug(
                "Accessory %s: no send_command on protocol",
                entity._accessory_key,
            )
            return
        try:
            await sender(mcode)
        except Exception as err:
            _LOGGER.debug(
                "Accessory %s send_command %s failed: %s",
                entity._accessory_key, mcode, err,
            )
        return
    try:
        await tunnel(mcode, entity._definition.prefix)
    except Exception as err:
        _LOGGER.debug(
            "Accessory %s passthrough write %s failed: %s",
            entity._accessory_key, mcode, err,
        )


def build_accessory_entities(
    coordinator: XtoolCoordinator,
    accessory: AccessoryState,
) -> list[Any]:
    """Build the per-platform entity set for one connected accessory.

    Specs whose ``field`` isn't present in the accessory's parsed
    fields dict are skipped — keeps cross-variant definitions
    (e.g. the unified Purifier spec) from registering entities
    the device's wire shape doesn't actually carry. Specs without
    a ``field`` (action buttons, write-only selects) always build.

    An ``UpdateEntity`` is added automatically for every definition
    that declares a non-empty ``firmware_content_id`` — accessory
    firmware lives in the same cloud bundles as the laser firmware,
    so the same cloud-check helper covers both.
    """
    definition = get_definition(accessory.type_id)
    if definition is None:
        return []
    out: list[Any] = []
    fields = accessory.fields
    specs = definition.entities
    listed_only = coordinator.model.has_listed_accessories
    if accessory.via_platform:
        # Only the controls confirmed on the platform 2.0 path; none
        # where nothing is passed to the accessory
        specs = definition.platform_entities if definition.platform_entities is not None and not listed_only else tuple(
            spec for spec in definition.entities
            if spec.write_mcode is None and spec.write_action is None
        )
    has_update_entity = bool(definition.firmware_content_id) and not listed_only
    for spec in specs:
        cls = _PLATFORM_TO_CLASS.get(spec.platform)
        if cls is None:
            continue
        if spec.field is not None and spec.field not in fields:
            continue
        # When an update entity surfaces the firmware version, suppress
        # the redundant ``version`` sensor — the user already sees the
        # installed version on the update entity itself.
        if has_update_entity and spec.platform == "sensor" and spec.field == "version":
            continue
        out.append(cls(coordinator, definition, accessory.sn, spec))
    if has_update_entity:
        out.append(_AccessoryUpdate(coordinator, definition, accessory.sn))
    _remove_retired_entities(coordinator, definition, accessory.sn)
    return out


def _remove_retired_entities(
    coordinator: XtoolCoordinator,
    definition: AccessoryDefinition,
    sn: str,
) -> None:
    """Remove registry entries of entities this accessory no longer has.

    Without this, an entity dropped from the accessory's spec stays on
    the device page as unavailable until the user deletes it.
    """
    if not definition.retired_entities:
        return
    hass = getattr(coordinator, "hass", None)
    if hass is None:
        return
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    sn_slug = sn.replace(":", "_").replace(" ", "_")
    prefix = f"{coordinator.serial_number}_accessory_{definition.type_id.lower()}_{sn_slug}_"
    for platform, key in definition.retired_entities:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, prefix + key)
        if entity_id is not None:
            _LOGGER.info("Removing retired accessory entity %s", entity_id)
            registry.async_remove(entity_id)
