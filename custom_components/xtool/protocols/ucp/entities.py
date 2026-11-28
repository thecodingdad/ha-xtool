"""UCP family entities (xTool C1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.event import EventDeviceClass
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTime,
)

from ...entity import XtoolRestoringBinarySensor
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
)


def build_ucp_sensors(coordinator: XtoolCoordinator) -> list[SensorEntity]:
    return [XtoolSensor(coordinator, description) for description in SENSOR_DESCRIPTIONS]


class _UcpBinarySensor(XtoolRestoringBinarySensor, BinarySensorEntity):
    """A boolean of the device state (``state.<key>``)."""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        device_class: BinarySensorDeviceClass | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._state_attr = key
        self._set_unique_id(key)
        self._attr_translation_key = key
        self._attr_device_class = device_class

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        live = None if data is None else getattr(data, self._state_attr)
        return self._is_on_or_restored(live)


def build_ucp_binary_sensors(coordinator: XtoolCoordinator) -> list[BinarySensorEntity]:
    return [
        _UcpBinarySensor(coordinator, "cover_open", BinarySensorDeviceClass.OPENING),
        _UcpBinarySensor(coordinator, "material_loaded"),
    ]


UCP_BUTTON_EVENT_TYPES: tuple[str, ...] = ("short_press", "long_press", "double_press")


class UcpButtonEvent(XtoolEvent):
    """Presses of the device's button (``input.button@1.Pressed``)."""

    _kind = "button"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "button", UCP_BUTTON_EVENT_TYPES)


def build_ucp_events(coordinator: XtoolCoordinator) -> list[EventEntity]:
    return [UcpButtonEvent(coordinator)]


class UcpFirmwareUpdate(XtoolFirmwareUpdate):
    """New firmware from xTool's cloud (reported; installing is Studio's)."""


def build_ucp_updates(coordinator: XtoolCoordinator) -> list[UpdateEntity]:
    if coordinator.model.firmware_content_id:
        return [UcpFirmwareUpdate(coordinator)]
    return []
