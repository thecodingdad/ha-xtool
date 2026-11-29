"""UCP family entities (xTool C1)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from homeassistant.components.event import EventDeviceClass
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTime,
)
from homeassistant.exceptions import HomeAssistantError

from ...const import DOMAIN
from ...entity import XtoolEntity, XtoolRestoringBinarySensor
from ...event import XtoolEvent
from ...sensor import XtoolSensor, XtoolSensorEntityDescription
from ...update import XtoolFirmwareUpdate

if TYPE_CHECKING:
    from homeassistant.components.event import EventEntity
    from homeassistant.components.update import UpdateEntity

    from ...coordinator import XtoolCoordinator


def _ink(color: str) -> XtoolSensorEntityDescription:
    return XtoolSensorEntityDescription(
        key=f"inkjet_ink_{color}",
        translation_key=f"inkjet_ink_{color}",
        icon="mdi:water",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: getattr(state, f"inkjet_ink_{color}"),
    )


SENSOR_DESCRIPTIONS: tuple[XtoolSensorEntityDescription, ...] = (
    XtoolSensorEntityDescription(
        key="task_progress",
        translation_key="task_progress",
        icon="mdi:progress-clock",
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda state, _: state.task_progress,
    ),
    *(_ink(color) for color in ("c", "m", "y", "k")),
    XtoolSensorEntityDescription(
        key="tool_slot_a",
        translation_key="tool_slot_a",
        icon="mdi:printer",
        value_fn=lambda state, _: state.tool_slot_a,
    ),
    XtoolSensorEntityDescription(
        key="tool_slot_b",
        translation_key="tool_slot_b",
        icon="mdi:knife",
        value_fn=lambda state, _: state.tool_slot_b,
    ),
    XtoolSensorEntityDescription(
        key="ip_address",
        translation_key="ip_address",
        icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: state.ip_address,
    ),
    XtoolSensorEntityDescription(
        key="inkjet_type",
        translation_key="inkjet_type",
        icon="mdi:water",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: state.c1_inkjet_type,
    ),
    XtoolSensorEntityDescription(
        key="session_count",
        translation_key="session_count",
        icon="mdi:counter",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, _: state.session_count,
    ),
    XtoolSensorEntityDescription(
        key="last_job_time",
        translation_key="last_job_time",
        icon="mdi:timer-check",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda state, _: state.last_job_time_seconds,
    ),
    XtoolSensorEntityDescription(
        key="working_seconds",
        translation_key="working_time",
        icon="mdi:timer-cog",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, _: state.working_seconds,
    ),
    XtoolSensorEntityDescription(
        key="standby_seconds",
        translation_key="standby_time",
        icon="mdi:timer-sand",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda state, _: state.standby_seconds,
    ),
    XtoolSensorEntityDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: state.wifi_signal,
    ),
    XtoolSensorEntityDescription(
        key="error_code",
        translation_key="error_code",
        icon="mdi:alert-circle-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: state.error_code,
    ),
)


def build_ucp_sensors(coordinator: XtoolCoordinator) -> list[SensorEntity]:
    current_keys = {"inkjet_ink_c", "inkjet_ink_m", "inkjet_ink_y", "inkjet_ink_k", "inkjet_type", "ip_address"}
    return [
        (_UcpCurrentSensor if description.key in current_keys else XtoolSensor)(coordinator, description)
        for description in SENSOR_DESCRIPTIONS
    ]


class _UcpCurrentSensor(XtoolSensor):
    """C1 readings where a missing current poll must not replay history."""

    def _value_or_restored(self, live):
        return live


class _UcpBinarySensor(XtoolRestoringBinarySensor, BinarySensorEntity):
    """A boolean of the device state (``state.<key>``)."""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        device_class: BinarySensorDeviceClass | None = None,
        state_attr: str | None = None,
        entity_category: EntityCategory | None = None,
        current_only: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._state_attr = state_attr or key
        self._current_only = current_only
        self._set_unique_id(key)
        self._attr_translation_key = key
        self._attr_device_class = device_class
        self._attr_entity_category = entity_category
        if current_only:
            self._attr_entity_registry_enabled_default = True

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        live = None if data is None else getattr(data, self._state_attr)
        return live if self._current_only else self._is_on_or_restored(live)


def build_ucp_binary_sensors(coordinator: XtoolCoordinator) -> list[BinarySensorEntity]:
    return [
        _UcpBinarySensor(coordinator, "cover_open", BinarySensorDeviceClass.OPENING),
        _UcpBinarySensor(coordinator, "material_loaded", current_only=True),
        _UcpBinarySensor(coordinator, "mat_present", state_attr="c1_mat_present", entity_category=EntityCategory.DIAGNOSTIC, current_only=True),
        _UcpBinarySensor(coordinator, "material_on_mat", state_attr="c1_material_on_mat", entity_category=EntityCategory.DIAGNOSTIC, current_only=True),
        # On while the device is in its ``error`` mode
        _UcpBinarySensor(
            coordinator, "alarm", BinarySensorDeviceClass.PROBLEM, "alarm_present", EntityCategory.DIAGNOSTIC,
        ),
    ]


# --- Jobs ---------------------------------------------------------------------


class _UcpJobButton(XtoolEntity, ButtonEntity):
    """Pause, resume or cancel the running job, as Studio does (JobServiceV2)."""

    def __init__(self, coordinator: XtoolCoordinator, action: str, icon: str) -> None:
        super().__init__(coordinator)
        self._action = action
        self._set_unique_id(f"{action}_job")
        self._attr_translation_key = f"{action}_job"
        self._attr_icon = icon

    async def async_press(self) -> None:
        if not await self.coordinator.protocol.control_job(self._action):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key=f"no_job_to_{self._action}")
        await self.coordinator.async_request_refresh()


def build_ucp_buttons(coordinator: XtoolCoordinator) -> list[ButtonEntity]:
    return [
        _UcpJobButton(coordinator, "pause", "mdi:pause"),
        _UcpJobButton(coordinator, "resume", "mdi:play"),
        _UcpJobButton(coordinator, "cancel", "mdi:stop"),
    ]


UCP_JOB_EVENT_TYPES: tuple[str, ...] = ("started", "paused", "resumed", "cancelled", "finished", "failed")


class UcpJobEvent(XtoolEvent):
    """The jobs' changes, from the device's job list."""

    _kind = "job"
    _attr_icon = "mdi:briefcase-check"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "job", UCP_JOB_EVENT_TYPES)


# --- Settings -----------------------------------------------------------------


class _UcpSetting(XtoolEntity):
    """A setting of Studio's C1 extension, by the device's key."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: XtoolCoordinator, preference: str, key: str) -> None:
        super().__init__(coordinator)
        self._preference = preference
        self._set_unique_id(key)
        self._attr_translation_key = key

    def _value(self) -> Any:
        data = self.coordinator.data
        return None if data is None else data.device_config.get(self._preference)

    @property
    def available(self) -> bool:
        return super().available and self._value() is not None

    async def _write(self, value: Any) -> None:
        data = self.coordinator.data
        if data is None:
            return
        # Shown at once; the device reports the change as an event
        await self.coordinator.async_write(
            {"device_config": {**data.device_config, self._preference: value}},
            self.coordinator.protocol.set_preference(self._preference, value),
        )


class UcpSettingSwitch(_UcpSetting, SwitchEntity):
    """An on / off setting."""

    @property
    def is_on(self) -> bool | None:
        value = self._value()
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(False)


class UcpScanPrecision(_UcpSetting, SelectEntity):
    """Studio: Scan precision (the scanner's resolution, 300 or 600 DPI)."""

    _attr_icon = "mdi:line-scan"
    _attr_options = ["300", "600"]

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "cis_dpi", "scan_precision")

    @property
    def current_option(self) -> str | None:
        value = self._value()
        return None if value is None else str(value)

    async def async_select_option(self, option: str) -> None:
        await self._write(int(option))


def build_ucp_switches(coordinator: XtoolCoordinator) -> list[SwitchEntity]:
    return [
        UcpSettingSwitch(coordinator, preference, key)
        for preference, key in (
            ("auto_feed", "auto_feed"),
            ("ink_pre_print_enabled", "ink_pre_print_maintenance"),
            ("ink_post_print_enabled", "ink_post_print_maintenance"),
            ("ink_scheduled_enabled", "ink_scheduled_maintenance"),
        )
    ]


def build_ucp_selects(coordinator: XtoolCoordinator) -> list[SelectEntity]:
    return [UcpScanPrecision(coordinator)]


# --- Events -------------------------------------------------------------------


UCP_BUTTON_EVENT_TYPES: tuple[str, ...] = ("short_press", "double_press", "long_press")


class UcpButtonEvent(XtoolEvent):
    """Presses of the device's button (``input.button@1``)."""

    _kind = "button"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "button", UCP_BUTTON_EVENT_TYPES)


def build_ucp_events(coordinator: XtoolCoordinator) -> list[EventEntity]:
    return [UcpButtonEvent(coordinator), UcpJobEvent(coordinator)]


class UcpFirmwareUpdate(XtoolFirmwareUpdate):
    """New firmware from xTool's cloud (reported; installing is Studio's)."""


def build_ucp_updates(coordinator: XtoolCoordinator) -> list[UpdateEntity]:
    if coordinator.model.firmware_content_id:
        return [UcpFirmwareUpdate(coordinator)]
    return []
