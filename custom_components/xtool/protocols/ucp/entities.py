"""UCP family entities — job sensors and the job event."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfTime

from ...const import task_id_value
from ...coordinator import XtoolCoordinator
from ...event import XtoolEvent
from ...sensor import XtoolSensor, XtoolSensorEntityDescription

SENSOR_DESCRIPTIONS: tuple[XtoolSensorEntityDescription, ...] = (
    XtoolSensorEntityDescription(
        key="task_progress",
        translation_key="task_progress",
        icon="mdi:progress-clock",
        native_unit_of_measurement="%",
        suggested_display_precision=0,
        value_fn=lambda state, _: state.task_progress,
    ),
    XtoolSensorEntityDescription(
        key="task_time",
        translation_key="task_time",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda state, _: state.task_time,
    ),
    XtoolSensorEntityDescription(
        key="last_job_time",
        translation_key="last_job_time",
        icon="mdi:timer-check",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda state, _: state.last_job_time_seconds or None,
    ),
    XtoolSensorEntityDescription(
        key="task_id",
        translation_key="task_id",
        icon="mdi:identifier",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda state, _: task_id_value(state.status, state.task_id),
    ),
    XtoolSensorEntityDescription(
        key="ip_address",
        translation_key="ip_address",
        icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _, coord: coord.host,
    ),
)

UCP_JOB_EVENT_TYPES: tuple[str, ...] = (
    "started",
    "paused",
    "resumed",
    "cancelled",
    "finished",
    "failed",
)


class UcpJobEvent(XtoolEvent):
    _kind = "job"
    _attr_icon = "mdi:cog-play"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "job", UCP_JOB_EVENT_TYPES)


def build_ucp_sensors(coordinator: XtoolCoordinator) -> list[SensorEntity]:
    return [XtoolSensor(coordinator, description) for description in SENSOR_DESCRIPTIONS]


def build_ucp_events(coordinator: XtoolCoordinator) -> list[EventEntity]:
    return [UcpJobEvent(coordinator)]
