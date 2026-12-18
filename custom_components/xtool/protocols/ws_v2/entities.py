"""WS-V2 entities — full S1-scale coverage for V2-firmware devices.

Coverage is gated by the ``XtoolDeviceModel`` capability flags in
``ws_v2/models.py`` so per-model variation stays accurate. Action
paths use the helpers added in ``WSV2Protocol``:

- ``set_config(key, value)``        → /v1/device/configs PUT
- ``set_peripheral(type, action)``  → /v1/peripheral/control PUT
- ``set_mode(mode)``                → /v1/device/mode PUT
- ``camera_snap(type)``             → /v1/camera/snap GET (JPEG bytes)

See ``docs/PROTOCOL.md`` § "WS-V2 protocol" for the wire-level
contract and ``custom_components/xtool/protocols/rest/entities.py``
for the V1 REST equivalents whose patterns we mirror.
"""

from __future__ import annotations

import asyncio
import dataclasses
import time
from datetime import timedelta
from functools import partial
import logging
import math
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.button import ButtonEntity
from aiohttp import web
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.image import ImageEntity
from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ColorMode,
    LightEntity,
)
from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode, RestoreNumber
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
)
from homeassistant.components.update import UpdateEntity
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.const import (
    EntityCategory,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfLength,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from ...const import BRIGHTNESS_HA_MAX, DOMAIN, XtoolStatus, task_id_value
from .protocol import round_focus
from .protocol_dt002 import DT002_AIR_PURIFIER_ON_SPEED
from ...coordinator import XtoolCoordinator
from ...entity import (
    XtoolEntity,
    XtoolReadOnlyEntity,
    XtoolRestoringBinarySensor,
    XtoolRestoringSensor,
)
from ...event import XtoolEvent
from ...sensor import XtoolSensor, XtoolSensorEntityDescription
from ...update import XtoolFirmwareUpdate
from .. import tool_heads
from .live_video import LiveStreamSource
from .camera_correction import (
    CALIBRATED_AREA_MM,
    CameraCalibration,
    CameraView,
    calibration_overlay,
    correct_image,
    parse_calibration,
    perspective_image,
    rotate_image,
    turn_image,
)

_LOGGER = logging.getLogger(__name__)

# A still image younger than this is served again instead of taking a
# new one, so several viewers (thumbnails, the live view) share photos.
MIN_SNAPSHOT_INTERVAL = timedelta(seconds=2)
# When a new photo fails, the last one is served only while it is
# younger than this, so a stale picture is not shown as current.
MAX_SNAPSHOT_AGE = timedelta(seconds=60)
# A photo just taken answers picture requests for this long
PICTURE_REUSE_SECONDS = 2.0
# Time from the start of one live-view frame to the next. These
# lasers have no live video: the firmware answers
# ``/v1/platform/camera/live`` with "camera disabled", and Studio only
# takes photos. A photo (``/v1/camera/snap`` plus the file download)
# takes about 0.3 s on the F2 Ultra UV, and the protocol takes one
# photo at a time, so this gives about 2.5 frames per second.
LIVE_FRAME_INTERVAL = 0.4
# Thumbnail refresh interval (seconds). Home Assistant changes each
# camera's access token, and so its picture URL, every 5 minutes;
# the device page reloads the picture only then. Each camera has a
# number entity to change that.
THUMBNAIL_REFRESH_DEFAULT = 300
THUMBNAIL_REFRESH_MIN = 5
THUMBNAIL_REFRESH_MAX = 600
THUMBNAIL_REFRESH_STEP = 5
# A live view whose viewer has not read a frame for this long is ended.
LIVE_WRITE_TIMEOUT = 10.0
# Seconds before reading the camera calibration again after it failed.
CALIBRATION_RETRY = 300.0


# --- Sensors -----------------------------------------------------------

WSV2_SENSOR_DESCRIPTIONS: tuple[XtoolSensorEntityDescription, ...] = (
    XtoolSensorEntityDescription(
        key="task_id",
        translation_key="task_id",
        icon="mdi:identifier",
        entity_category=EntityCategory.DIAGNOSTIC,
        # Studio-side UUID; rarely meaningful to a HA user — opt-in.
        entity_registry_enabled_default=False,
        value_fn=lambda state, _: task_id_value(state.status, state.task_id),
    ),
    # ``task_name`` / loaded-G-code filename entity intentionally
    # absent — F1V2 firmware decompile shows ``fileName`` string
    # in laserservice but no V2 endpoint or push surfaces it. The
    # only thing ``/v1/processing/progress`` returns is
    # ``{"progress": "%f"}`` (percent only). Restore once a future
    # firmware / log capture confirms a real wire-source.
    # ``working_mode`` diagnostic sensor removed in v2.5.4 — the
    # firmware ``workingMode`` field on F-series V2 carries the
    # ``"NORMAL"`` (stationary) / ``"HANDLE"`` (handheld) enum that
    # mirrors the Stops-when-moved switch, which already surfaces
    # the bool. Showing the raw enum string was confusing.
    # REST / D-series still use
    # ``state.working_mode`` for genuine job-mode tracking.
    XtoolSensorEntityDescription(
        key="task_time",
        translation_key="task_time",
        icon="mdi:timer",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        value_fn=lambda state, _: state.task_time or None,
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
        key="cpu_temp",
        translation_key="cpu_temp",
        icon="mdi:cpu-64-bit",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda state, _: state.cpu_temp,
    ),
)

_INKJET_STATUS_OPTIONS = ["normal", "low", "empty"]

# Lifetime-counter descriptions shared by ``has_runtime_stats``,
# ``has_lifetime_counters`` and ``has_process_statistics``.
_LAST_JOB_TIME_DESCRIPTION = XtoolSensorEntityDescription(
    key="last_job_time",
    translation_key="last_job_time",
    icon="mdi:timer-check",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    device_class=SensorDeviceClass.DURATION,
    value_fn=lambda state, _: state.last_job_time_seconds or None,
)
_WORKING_TIME_DESCRIPTION = XtoolSensorEntityDescription(
    key="working_seconds",
    translation_key="working_time",
    icon="mdi:timer-cog",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    # A lifetime total reads best in hours (19.7 h, not 70922 s). HA
    # converts units only for the duration device class.
    device_class=SensorDeviceClass.DURATION,
    suggested_unit_of_measurement=UnitOfTime.HOURS,
    suggested_display_precision=1,
    state_class=SensorStateClass.TOTAL_INCREASING,
    value_fn=lambda state, _: state.working_seconds,
)
_STANDBY_TIME_DESCRIPTION = XtoolSensorEntityDescription(
    key="standby_seconds",
    translation_key="standby_time",
    icon="mdi:timer-sand",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    device_class=SensorDeviceClass.DURATION,
    suggested_unit_of_measurement=UnitOfTime.HOURS,
    # The P3 (WS-V2) counts it down at times (605264 → 605092, #87)
    state_class=SensorStateClass.TOTAL,
    value_fn=lambda state, _: state.standby_seconds,
)

# Shared by ``has_inkjet_sensors`` (DT001) and ``has_ambient_sensors``.
_AMBIENT_TEMP_DESCRIPTION = XtoolSensorEntityDescription(
    key="ambient_temp",
    translation_key="ambient_temp",
    icon="mdi:thermometer",
    device_class=SensorDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda state, _: state.ambient_temp,
)
_AMBIENT_HUMIDITY_DESCRIPTION = XtoolSensorEntityDescription(
    key="ambient_humidity",
    translation_key="ambient_humidity",
    icon="mdi:water-percent",
    device_class=SensorDeviceClass.HUMIDITY,
    native_unit_of_measurement=PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda state, _: state.ambient_humidity,
)

_WIFI_SIGNAL_DESCRIPTION = XtoolSensorEntityDescription(
    key="wifi_signal",
    translation_key="wifi_signal",
    device_class=SensorDeviceClass.SIGNAL_STRENGTH,
    native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=lambda state, _: state.wifi_signal,
)
# M2: from the Wi-Fi push; off until turned on
_WIFI_INFO_DESCRIPTIONS = (
    dataclasses.replace(_WIFI_SIGNAL_DESCRIPTION, entity_registry_enabled_default=False),
    XtoolSensorEntityDescription(
        key="wifi_ssid",
        translation_key="wifi_ssid",
        icon="mdi:wifi",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda state, _: state.wifi_ssid,
    ),
    XtoolSensorEntityDescription(
        key="wifi_channel",
        translation_key="wifi_channel",
        icon="mdi:wifi-cog",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda state, _: state.wifi_channel,
    ),
)
_POSITION_X_DESCRIPTION = XtoolSensorEntityDescription(
    key="position_x",
    translation_key="laser_position_x",
    icon="mdi:axis-x-arrow",
    native_unit_of_measurement=UnitOfLength.MILLIMETERS,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda state, _: state.position_x,
)
_POSITION_Y_DESCRIPTION = XtoolSensorEntityDescription(
    key="position_y",
    translation_key="laser_position_y",
    icon="mdi:axis-y-arrow",
    native_unit_of_measurement=UnitOfLength.MILLIMETERS,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda state, _: state.position_y,
)

# Sensors that are gated by capability flags
_GATED_SENSOR_DESCRIPTIONS: tuple[
    tuple[XtoolSensorEntityDescription, str], ...
] = (
    (
        # Studio's lens names, shortened: Surface (big field lens),
        # Inner (small), or None (no lens detected).
        XtoolSensorEntityDescription(
            key="engraving_lens",
            translation_key="engraving_lens",
            icon="mdi:camera-iris",
            device_class=SensorDeviceClass.ENUM,
            options=["big", "small", "none"],
            value_fn=lambda state, _: state.engraving_lens,
        ),
        "has_laser_info",
    ),
    (_WIFI_SIGNAL_DESCRIPTION, "has_laser_info"),
    (_WIFI_SIGNAL_DESCRIPTION, "has_wifi_signal"),
    *((description, "has_wifi_info") for description in _WIFI_INFO_DESCRIPTIONS),
    *(
        (
            XtoolSensorEntityDescription(
                key=key,
                translation_key=key,
                device_class=SensorDeviceClass.TEMPERATURE,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=1,
                entity_category=EntityCategory.DIAGNOSTIC,
                value_fn=lambda state, _, key=key: getattr(state, key),
            ),
            "has_head_temperature",
        )
        for key in ("laser_head_temperature", "enclosure_temperature")
    ),
    (_POSITION_X_DESCRIPTION, "has_laser_head_position"),
    (_POSITION_X_DESCRIPTION, "has_xy_position"),
    (_POSITION_Y_DESCRIPTION, "has_laser_head_position"),
    (_POSITION_Y_DESCRIPTION, "has_xy_position"),
    (
        # X1: the laser backpack fitted (Studio's badges B1-B4)
        XtoolSensorEntityDescription(
            key="laser_backpack",
            translation_key="laser_backpack",
            icon="mdi:bag-personal",
            device_class=SensorDeviceClass.ENUM,
            options=["none", "fiber_30w", "mopa_60w", "uv_5w", "uv_mopa"],
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.laser_backpack,
        ),
        "has_laser_modules",
    ),
    (
        XtoolSensorEntityDescription(
            key="position_z",
            translation_key="laser_position_z",
            icon="mdi:axis-z-arrow",
            native_unit_of_measurement=UnitOfLength.MILLIMETERS,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.position_z,
        ),
        "has_z_axis",
    ),
    (
        XtoolSensorEntityDescription(
            key="last_distance_mm",
            translation_key="last_distance",
            icon="mdi:ruler",
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfLength.MILLIMETERS,
            value_fn=lambda state, _: state.last_distance_mm,
        ),
        "has_distance_measure",
    ),
    (
        XtoolSensorEntityDescription(
            key="water_temperature",
            translation_key="water_temperature",
            icon="mdi:water-thermometer",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.water_temperature,
        ),
        "has_water_cooling",
    ),
    (
        XtoolSensorEntityDescription(
            key="water_flow",
            translation_key="water_flow",
            icon="mdi:water-pump",
            device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
            native_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.water_flow,
        ),
        "has_water_cooling",
    ),
    (
        XtoolSensorEntityDescription(
            key="z_temperature",
            translation_key="z_temperature",
            icon="mdi:thermometer",
            device_class=SensorDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.z_temperature,
        ),
        "has_z_temp",
    ),
    (
        XtoolSensorEntityDescription(
            key="workhead_id",
            translation_key="workhead_id",
            icon="mdi:tools",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.workhead_id or None,
        ),
        "has_workhead_id",
    ),
    (
        XtoolSensorEntityDescription(
            key="workhead_id",
            translation_key="workhead_id",
            icon="mdi:tools",
            device_class=SensorDeviceClass.ENUM,
            options=tool_heads.TOOL_HEAD_OPTIONS,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.workhead_id or None,
        ),
        "has_tool_heads",
    ),
    (
        XtoolSensorEntityDescription(
            key="basic_carriage",
            translation_key="basic_carriage",
            icon="mdi:toolbox",
            device_class=SensorDeviceClass.ENUM,
            options=tool_heads.BASIC_CARRIAGE_OPTIONS,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.basic_carriage,
        ),
        "has_tool_heads",
    ),
    (
        XtoolSensorEntityDescription(
            key="blade",
            translation_key="blade",
            icon="mdi:knife",
            device_class=SensorDeviceClass.ENUM,
            options=tool_heads.BLADE_OPTIONS,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.blade,
            available_fn=lambda state: state.workhead_id == tool_heads.MULTI_FUNCTION_CARRIAGE,
        ),
        "has_tool_heads",
    ),
    (
        XtoolSensorEntityDescription(
            key="gyro_x",
            translation_key="gyro_x",
            icon="mdi:axis-x-arrow",
            entity_category=EntityCategory.DIAGNOSTIC,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.gyro_x,
        ),
        "has_gyro",
    ),
    (
        XtoolSensorEntityDescription(
            key="gyro_y",
            translation_key="gyro_y",
            icon="mdi:axis-y-arrow",
            entity_category=EntityCategory.DIAGNOSTIC,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.gyro_y,
        ),
        "has_gyro",
    ),
    (
        XtoolSensorEntityDescription(
            key="gyro_z",
            translation_key="gyro_z",
            icon="mdi:axis-z-arrow",
            entity_category=EntityCategory.DIAGNOSTIC,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.gyro_z,
        ),
        "has_gyro",
    ),
    (_LAST_JOB_TIME_DESCRIPTION, "has_runtime_stats"),
    (_LAST_JOB_TIME_DESCRIPTION, "has_job_result_time"),
    (_WORKING_TIME_DESCRIPTION, "has_runtime_stats"),
    (_STANDBY_TIME_DESCRIPTION, "has_runtime_stats"),
    (
        XtoolSensorEntityDescription(
            key="tool_runtime_seconds",
            translation_key="tool_runtime",
            icon="mdi:tools",
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            device_class=SensorDeviceClass.DURATION,
            suggested_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value_fn=lambda state, _: state.tool_runtime_seconds,
        ),
        "has_tool_stats",
    ),
    (
        XtoolSensorEntityDescription(
            key="print_tool_type",
            translation_key="print_tool_type",
            icon="mdi:cog",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.print_tool_type or None,
        ),
        "has_tool_stats",
    ),
    # --- Inkjet sensors (M2, gated on has_inkjet) ------------------------
    #
    # Ink-volume value range is raw numeric — Studio's bundle exposes
    # the field without an explicit ceiling. Rendered as PERCENT
    # (best guess; a live M2 reading will confirm/refute). Icon
    # tinted per CMYK channel.
    (
        XtoolSensorEntityDescription(
            key="inkjet_ink_c",
            translation_key="inkjet_ink_c",
            icon="mdi:water",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.inkjet_ink_c,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_ink_m",
            translation_key="inkjet_ink_m",
            icon="mdi:water",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.inkjet_ink_m,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_ink_y",
            translation_key="inkjet_ink_y",
            icon="mdi:water",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.inkjet_ink_y,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_ink_k",
            translation_key="inkjet_ink_k",
            icon="mdi:water",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.inkjet_ink_k,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_sn",
            translation_key="inkjet_sn",
            icon="mdi:identifier",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.inkjet_sn or None,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_version",
            translation_key="inkjet_version",
            icon="mdi:tag",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.inkjet_version or None,
        ),
        "has_inkjet",
    ),
    (
        XtoolSensorEntityDescription(
            key="inkjet_toner_sn",
            translation_key="inkjet_toner_sn",
            icon="mdi:identifier",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.inkjet_toner_sn or None,
        ),
        "has_inkjet",
    ),
    # --- Apparel Printer inkjet sensors (gated on has_inkjet_sensors) ----
    (_AMBIENT_TEMP_DESCRIPTION, "has_inkjet_sensors"),
    (_AMBIENT_HUMIDITY_DESCRIPTION, "has_inkjet_sensors"),
    (
        XtoolSensorEntityDescription(
            key="heating_status",
            translation_key="heating_status",
            icon="mdi:radiator",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda state, _: state.heating_status,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="ink_cyan",
            translation_key="ink_cyan",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.ink_cyan,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="ink_black",
            translation_key="ink_black",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.ink_black,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="ink_magenta",
            translation_key="ink_magenta",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.ink_magenta,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="ink_white",
            translation_key="ink_white",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.ink_white,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="ink_yellow",
            translation_key="ink_yellow",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.ink_yellow,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="clean_water",
            translation_key="clean_water",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.clean_water,
        ),
        "has_inkjet_sensors",
    ),
    (
        XtoolSensorEntityDescription(
            key="waste_water",
            translation_key="waste_water",
            icon="mdi:water",
            device_class=SensorDeviceClass.ENUM,
            options=_INKJET_STATUS_OPTIONS,
            value_fn=lambda state, _: state.waste_water,
        ),
        "has_inkjet_sensors",
    ),
    # --- O1 Omni sensors (gated on has_ink_cartridges) ---------------------
    # Per-cartridge ink, moisturizing tanks and print-head temperatures
    # are built per slot in ``_build_dt002_slot_sensors``, because the
    # slot layout differs between O1 editions.
    (_AMBIENT_TEMP_DESCRIPTION, "has_ambient_sensors"),
    (_AMBIENT_HUMIDITY_DESCRIPTION, "has_ambient_sensors"),
    (_LAST_JOB_TIME_DESCRIPTION, "has_process_statistics"),
    (_WORKING_TIME_DESCRIPTION, "has_process_statistics"),
    (_STANDBY_TIME_DESCRIPTION, "has_process_statistics"),
    (_LAST_JOB_TIME_DESCRIPTION, "has_lifetime_counters"),
    (_WORKING_TIME_DESCRIPTION, "has_lifetime_counters"),
    (_WORKING_TIME_DESCRIPTION, "has_machine_info_worktime"),
    (_STANDBY_TIME_DESCRIPTION, "has_lifetime_counters"),
    (
        XtoolSensorEntityDescription(
            key="uv_lamp_runtime",
            translation_key="uv_lamp_runtime",
            icon="mdi:lightbulb-on-outline",
            entity_category=EntityCategory.DIAGNOSTIC,
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value_fn=lambda state, _: state.uv_lamp_runtime_seconds,
        ),
        "has_lifetime_counters",
    ),
    (
        XtoolSensorEntityDescription(
            key="job_name",
            translation_key="job_name",
            icon="mdi:file-document-outline",
            value_fn=lambda state, _: state.job_name or None,
        ),
        "has_ink_cartridges",
    ),
    (
        XtoolSensorEntityDescription(
            key="job_progress",
            translation_key="job_progress",
            icon="mdi:progress-clock",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.job_progress,
        ),
        "has_ink_cartridges",
    ),
    (
        XtoolSensorEntityDescription(
            key="job_time_remaining",
            translation_key="job_time_remaining",
            icon="mdi:timer-sand",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            value_fn=lambda state, _: state.job_time_remaining,
        ),
        "has_ink_cartridges",
    ),
    (
        XtoolSensorEntityDescription(
            key="queued_jobs",
            translation_key="queued_jobs",
            icon="mdi:tray-full",
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda state, _: state.queued_jobs,
        ),
        "has_ink_cartridges",
    ),
    (
        XtoolSensorEntityDescription(
            key="air_purifier_runtime",
            translation_key="air_purifier_runtime",
            icon="mdi:air-filter",
            entity_category=EntityCategory.DIAGNOSTIC,
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value_fn=lambda state, _: state.air_purifier_runtime_seconds,
        ),
        "has_lifetime_counters",
    ),
)


# --- O1 Omni per-slot sensors ------------------------------------------


class _DT002TankSensor(XtoolRestoringSensor, SensorEntity):
    """Remaining % of one ink cartridge or moisturizing tank (O1 Omni).

    One entity per slot reported by the first poll. The display name
    carries the cartridge colour ("UV Cyan ink", "DTG White ink") via
    a translation placeholder; raw millilitres and the low flag ride
    along as attributes.
    """

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        bucket: str,
        slot_key: str,
        translation_key: str,
        placeholders: dict[str, str],
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._bucket = bucket
        self._slot_key = slot_key
        self._attr_translation_key = translation_key
        self._attr_translation_placeholders = placeholders
        self._attr_icon = icon
        prefix = "ink" if bucket == "ink_cartridges" else "moisturizing"
        self._set_unique_id(f"{prefix}_{slot_key}")

    def _slot(self) -> dict[str, Any]:
        data = self.coordinator.data
        if data is None:
            return {}
        return getattr(data, self._bucket, {}).get(self._slot_key) or {}

    @property
    def native_value(self) -> float | None:
        slot = self._slot()
        live = slot.get("percent") if slot else None
        return self._value_or_restored(live)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        slot = self._slot()
        return {
            "installed": slot.get("exist"),
            "low": slot.get("low"),
            "remaining_ml": slot.get("remain_ml"),
            "capacity_ml": slot.get("full_ml"),
        }


class _DT002HeadTempSensor(XtoolRestoringSensor, SensorEntity):
    """Print-head temperature for one ink path (O1 Omni)."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "print_head_temperature"
    _attr_icon = "mdi:printer-3d-nozzle-heat"

    def __init__(self, coordinator: XtoolCoordinator, head: int) -> None:
        super().__init__(coordinator)
        self._head = head
        self._attr_translation_placeholders = {"head": str(head)}
        self._set_unique_id(f"print_head_{head}_temperature")

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        live = None
        if data is not None:
            live = data.print_head_temperatures.get(self._head)
        return self._value_or_restored(live)


class _DT002AlarmsSensor(XtoolReadOnlyEntity, SensorEntity):
    """Number of active alarms, with the code / level / message list.

    The O1 pushes its full alarm list on every change (door open,
    cartridge missing, waste tank full, …). The state is the count so
    automations can trigger on ``> 0``; the attribute carries the
    detail. Codes match the ones shown in xTool Studio.
    """

    _attr_translation_key = "active_alarms"
    _attr_icon = "mdi:alert-circle-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("active_alarms")

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        if data is None:
            return None
        return len(data.active_alarms)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        alarms = list(data.active_alarms) if data is not None else []
        return {
            "alarms": alarms,
            "codes": [a.get("code") for a in alarms],
        }


def _build_dt002_slot_sensors(
    coordinator: XtoolCoordinator,
) -> list[SensorEntity]:
    """Per-slot O1 sensors, each added when its slot first reports.

    The slot layout differs between O1 editions, and an O1 that is
    asleep when the entry loads reports no cartridges or heads, so
    slots that report later are added then. Empty slots that report
    no capacity (e.g. the spare DTG white slot on the UV & DT edition)
    are added once a cartridge is installed there.
    """
    added: set[str] = set()

    def new_slot_sensors() -> list[SensorEntity]:
        data = coordinator.data
        if data is None:
            return []
        entities: list[SensorEntity] = []
        for key, slot in sorted(data.ink_cartridges.items()):
            if f"ink_{key}" in added or (
                not slot.get("exist") and not slot.get("full_ml")
            ):
                continue
            added.add(f"ink_{key}")
            entities.append(_DT002TankSensor(
                coordinator, "ink_cartridges", key, "ink_cartridge",
                {"name": str(slot.get("name") or key)}, "mdi:water",
            ))
        for key, slot in sorted(data.moisturizing_tanks.items()):
            if f"moisturizing_{key}" in added or (
                not slot.get("exist") and not slot.get("full_ml")
            ):
                continue
            added.add(f"moisturizing_{key}")
            entities.append(_DT002TankSensor(
                coordinator, "moisturizing_tanks", key, "moisturizing_tank",
                {"index": key}, "mdi:water-opacity",
            ))
        for head in sorted(data.print_head_temperatures):
            if f"head_{head}" in added:
                continue
            added.add(f"head_{head}")
            entities.append(_DT002HeadTempSensor(coordinator, head))
        return entities

    @callback
    def add_new_slot_sensors() -> None:
        entities = new_slot_sensors()
        if entities:
            coordinator.add_entities("sensor", entities)

    coordinator.config_entry.async_on_unload(
        coordinator.async_add_listener(add_new_slot_sensors)
    )
    return [*new_slot_sensors(), _DT002AlarmsSensor(coordinator)]


# --- Binary sensors ----------------------------------------------------


class _WSV2CoverSensor(XtoolRestoringBinarySensor, BinarySensorEntity):
    """Cover/lid open sensor for WS-V2 family models."""

    _attr_translation_key = "cover_open"
    _attr_device_class = BinarySensorDeviceClass.OPENING

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("cover_open")

    @property
    def is_on(self) -> bool | None:
        live: bool | None
        if self.coordinator.data is None:
            live = None
        else:
            live = self.coordinator.data.cover_open
        return self._is_on_or_restored(live)


class _WSV2BoolSensor(XtoolRestoringBinarySensor, BinarySensorEntity):
    """Generic V2 binary sensor — reads a boolean from ``state.<attr>``."""

    _state_attr: str = ""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        device_class: BinarySensorDeviceClass | None = None,
        entity_category: EntityCategory | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        if device_class is not None:
            self._attr_device_class = device_class
        if entity_category is not None:
            self._attr_entity_category = entity_category

    @property
    def is_on(self) -> bool | None:
        live: bool | None
        if self.coordinator.data is None:
            live = None
        else:
            live = getattr(self.coordinator.data, self._state_attr, None)
        return self._is_on_or_restored(live)


class _WSV2ExhaustFanInstallSensor(_WSV2BoolSensor):
    """Exhaust fan installation: Problem when the fan is not installed.

    Matches the warning Studio shows before a job, "Exhaust fan
    installation abnormal" (``device.gs.fan_install_advice``).
    """

    _state_attr = "smoking_fan_installed"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(
            coordinator, "smoking_fan_installation",
            BinarySensorDeviceClass.PROBLEM,
        )

    @property
    def is_on(self) -> bool | None:
        installed = (
            None if self.coordinator.data is None
            else self.coordinator.data.smoking_fan_installed
        )
        return self._is_on_or_restored(
            None if installed is None else not installed
        )


def _remove_retired_entity(
    coordinator: XtoolCoordinator, platform: str, key: str,
) -> None:
    """Remove the registry entry of an entity this model no longer has.

    Without this, it stays on the device page as unavailable until
    the user deletes it.
    """
    hass = getattr(coordinator, "hass", None)
    if hass is None:
        return
    from homeassistant.helpers import entity_registry as er

    from ...const import DOMAIN

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        platform, DOMAIN, f"{coordinator.serial_number}_{key}",
    )
    if entity_id is not None:
        _LOGGER.info("Removing retired entity %s", entity_id)
        registry.async_remove(entity_id)


def _bool_sensor_factory(
    state_attr: str,
    key: str,
    device_class: BinarySensorDeviceClass | None = None,
    entity_category: EntityCategory | None = None,
) -> type[_WSV2BoolSensor]:
    """Build a ``_WSV2BoolSensor`` subclass with the field bound."""
    cls = type(
        f"WSV2Bool_{key}",
        (_WSV2BoolSensor,),
        {"_state_attr": state_attr},
    )

    def _init(self: _WSV2BoolSensor, coordinator: XtoolCoordinator) -> None:
        _WSV2BoolSensor.__init__(
            self, coordinator, key, device_class, entity_category,
        )

    cls.__init__ = _init  # type: ignore[assignment]
    return cls


# --- Switches (configs PUT or peripheral control PUT) -----------------


class _WSV2ConfigSwitch(XtoolEntity, SwitchEntity):
    """Switch backed by a single key in ``/v1/device/configs``."""

    _attr_entity_category = EntityCategory.CONFIG
    _config_key: str = ""
    _state_attr: str = ""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        config_key: str,
        state_attr: str,
        enabled_default: bool = True,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        self._config_key = config_key
        self._state_attr = state_attr
        self._attr_entity_registry_enabled_default = enabled_default

    @property
    def is_on(self) -> bool | None:
        d = self.coordinator.data
        if d is None:
            return None
        return getattr(d, self._state_attr, None)

    # The value shows at once and is held until the ``/device/config``
    # push reports it (``coordinator.async_write``): a push sent before
    # the laser took the write still carries the old value, and shown
    # it bounced the switch ON→OFF→ON (Issue #4 v2.5.8 retest, Beep).
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: True},
            self.coordinator.protocol.set_config(self._config_key, True),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: False},
            self.coordinator.protocol.set_config(self._config_key, False),
        )


class _WSV2AccessControlSwitch(_WSV2ConfigSwitch):
    """Access control (``mdMode``), on the units Studio offers it on."""

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        # Disabled in the entity registry by default: it changes how
        # every job starts, so it is turned on only on purpose
        super().__init__(
            coordinator, "md_mode", "mdMode", "md_mode_enabled", enabled_default=False,
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.coordinator.access_control_supported is False:
            # Studio does not offer it on this unit: take the switch
            # away, and keep the SKU so the next setup does not make it
            entry = self.platform.config_entry if self.platform else None
            if entry is not None:
                ids = {"sku": self.coordinator.sku, "machine_style": self.coordinator.machine_style}
                self.hass.config_entries.async_update_entry(
                    entry, data={**entry.data, **{k: v for k, v in ids.items() if v}},
                )
            er.async_get(self.hass).async_remove(self.entity_id)
            return
        super()._handle_coordinator_update()


class _WSV2EnumConfigSwitch(XtoolEntity, SwitchEntity):
    """Switch backed by a string-valued config key on ``/v1/device/configs``.

    Maps a binary on/off UI to two firmware enum tokens (e.g.
    ``workingMode`` ↔ ``"HANDLE"`` / ``"NORMAL"`` on F2 Ultra UV's
    Stops-when-moved toggle).
    """

    _attr_entity_category = EntityCategory.CONFIG
    _config_key: str = ""
    _state_attr: str = ""
    _on_value: str = ""
    _off_value: str = ""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        config_key: str,
        state_attr: str,
        on_value: str,
        off_value: str,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        self._config_key = config_key
        self._state_attr = state_attr
        self._on_value = on_value
        self._off_value = off_value

    @property
    def is_on(self) -> bool | None:
        d = self.coordinator.data
        if d is None:
            return None
        return getattr(d, self._state_attr, None)

    async def async_turn_on(self, **kwargs: Any) -> None:
        # Held until the laser reports it, as _WSV2ConfigSwitch
        await self.coordinator.async_write(
            {self._state_attr: True},
            self.coordinator.protocol.set_config(self._config_key, self._on_value),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: False},
            self.coordinator.protocol.set_config(self._config_key, self._off_value),
        )


class _WSV2PeripheralSwitch(XtoolEntity, SwitchEntity):
    """Switch backed by ``/v1/peripheral/control`` PUT (action on/off)."""

    _peripheral_type: str = ""
    _state_attr: str = ""
    _extra: dict[str, Any] = {}

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        peripheral_type: str,
        state_attr: str,
        device_class: SwitchDeviceClass | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        self._peripheral_type = peripheral_type
        self._state_attr = state_attr
        if device_class is not None:
            self._attr_device_class = device_class
        self._extra = extra or {}

    @property
    def is_on(self) -> bool | None:
        d = self.coordinator.data
        if d is None:
            return None
        return getattr(d, self._state_attr, None)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: True},
            self.coordinator.protocol.set_peripheral(
                self._peripheral_type, action="on", **self._extra,
            ),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: False},
            self.coordinator.protocol.set_peripheral(
                self._peripheral_type, action="off", **self._extra,
            ),
        )


class _WSV2IRLedSwitch(_WSV2PeripheralSwitch, RestoreEntity):
    """Red-dot / IR-LED switch that survives HA restarts.

    The red dot is on whenever the laser powers on, so the protocol
    assumes it on after each new connection (unless the laser reports
    it), and HA's own commands are followed from there. The restored
    value below covers only the time before the first poll.

    Studio's ``controlRedLed`` bundle only defines a PUT route —
    firmware exposes no GET or push for the IR LED state, so a
    fresh HA start has no way to learn whether the LED is
    physically lit. The last HA-side write is the best proxy:
    restore it on ``async_added_to_hass`` and let the base
    ``_WSV2PeripheralSwitch`` optimistic write path keep it in
    sync from there.
    """

    _restored_is_on: bool | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self._restored_is_on = last.state == "on"
            if (
                self.coordinator.data is not None
                and getattr(self.coordinator.data, self._state_attr, None) is None
            ):
                setattr(
                    self.coordinator.data, self._state_attr,
                    self._restored_is_on,
                )

    @property
    def is_on(self) -> bool | None:
        live = super().is_on
        if live is not None:
            return live
        return self._restored_is_on


# --- Numbers -----------------------------------------------------------


class _WSV2ConfigNumber(XtoolEntity, NumberEntity):
    """Number backed by ``/v1/device/configs``."""

    _attr_entity_category = EntityCategory.CONFIG
    _config_key: str = ""
    _state_attr: str = ""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        config_key: str,
        state_attr: str,
        min_value: float,
        max_value: float,
        step: float = 1,
        unit: str | None = None,
        icon: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        self._config_key = config_key
        self._state_attr = state_attr
        self._attr_native_min_value = min_value
        self._attr_native_max_value = max_value
        self._attr_native_step = step
        if unit is not None:
            self._attr_native_unit_of_measurement = unit
        if icon is not None:
            self._attr_icon = icon

    @property
    def native_value(self) -> float | None:
        d = self.coordinator.data
        if d is None:
            return None
        v = getattr(d, self._state_attr, None)
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write(
            {self._state_attr: int(value)},
            self.coordinator.protocol.set_config(self._config_key, int(value)),
        )


class _WSV2ConfigSelect(XtoolEntity, SelectEntity):
    """Select backed by one config key, with the values Studio writes."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        config_key: str,
        state_attr: str,
        values: dict[str, int],
        icon: str,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(key)
        self._attr_translation_key = key
        self._attr_icon = icon
        self._config_key = config_key
        self._state_attr = state_attr
        self._values = values
        self._attr_options = list(values)

    @property
    def current_option(self) -> str | None:
        d = self.coordinator.data
        if d is None:
            return None
        value = getattr(d, self._state_attr)
        return next((option for option, v in self._values.items() if v == value), None)

    async def async_select_option(self, option: str) -> None:
        value = self._values[option]
        await self.coordinator.async_write(
            {self._state_attr: value},
            self.coordinator.protocol.set_config(self._config_key, value),
        )


class WSV2FocusHeight(XtoolEntity, NumberEntity):
    """Focus height as Studio's manual focus: the material thickness in mm.

    Only with the surface lens, as in Studio: with the inner engraving lens
    (or none) it is Unknown and moves are refused.

    Shows what Studio shows (laser-head Z minus 6). Setting it moves the
    head as Studio does; the ``xtool.focus`` action also moves it in
    steps. Moves are refused whenever Studio would refuse them.
    """

    _attr_translation_key = "focus_height"
    _attr_icon = "mdi:arrow-expand-vertical"
    _attr_device_class = NumberDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.MILLIMETERS
    _attr_native_min_value = 0.0
    _attr_native_max_value = 150.0
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("focus_height")

    @property
    def native_value(self) -> float | None:
        d = self.coordinator.data
        if d is None:
            return None
        # The height is a material thickness only with the surface lens
        if getattr(d, "engraving_lens", None) in ("small", "none"):
            return None
        return getattr(d, "focus_thickness", None)

    async def async_set_native_value(self, value: float) -> None:
        await self.async_focus(thickness=value)

    async def async_focus(
        self,
        step: float | None = None,
        steps: int = 1,
        thickness: float | None = None,
    ) -> dict[str, Any]:
        """Move to a thickness, or by ``step`` mm ``steps`` times.

        Returns the height it moved to. A move past 0 or 150 mm stops at
        that limit and then raises an error that says so, so Home
        Assistant shows the message.
        """
        protocol = self.coordinator.protocol
        reason = protocol.focus_refusal()
        if reason is not None:
            raise HomeAssistantError(f"Focus not moved: {reason}")
        current: float | None = None
        if thickness is None:
            current = self.native_value
            if current is None:
                raise HomeAssistantError(
                    "Focus not moved: the current focus height is not known yet"
                )
            thickness = current + (step or 0.0) * steps
        lowest = self._attr_native_min_value
        highest = self._attr_native_max_value
        target = round_focus(min(max(thickness, lowest), highest))
        message: str | None = None
        if target != round_focus(thickness):
            limit = "lower" if target == lowest else "upper"
            if current is not None:
                count = "1 step" if steps == 1 else f"{steps} steps"
                message = (
                    f"Focus moved to {target:.1f} mm, the {limit} limit. "
                    f"{count} of {step:+.1f} mm from {current:.1f} mm "
                    f"would have gone to {round_focus(thickness):.1f} mm."
                )
            else:
                message = (
                    f"Focus moved to {target:.1f} mm, the {limit} limit. "
                    f"{round_focus(thickness):.1f} mm is outside 0-150 mm."
                )
            _LOGGER.warning("%s: %s", self.entity_id, message)
        await protocol.focus_to(target)
        if message is not None:
            # Reported as an error so Home Assistant shows it; the move
            # itself was made.
            raise HomeAssistantError(message)
        return {"focus_height": target}


class WSV2DisplayBrightness(XtoolEntity, NumberEntity):
    """Display-screen brightness via ``/v1/peripheral/control``."""

    _attr_translation_key = "display_brightness"
    _attr_icon = "mdi:brightness-percent"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("display_brightness")

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.display_brightness

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write(
            {"display_brightness": int(value)},
            self.coordinator.protocol.set_peripheral(
                "digital_screen", action="set_brightness", value=int(value),
            ),
        )


# --- Selects ------------------------------------------------------------


# ``WSV2FlameAlarmSelect`` (3-state sensitivity Off/Low/High) removed
# in v2.5.4 — F-series V2 firmware types ``flameAlarm`` strictly as
# boolean (only the writable ``flame_alarm_v2`` switch survives). No
# firmware revision observed so far exposes a sensitivity-level
# select; if one does, re-introduce the entity + state field then.


# ``WSV2FlameLevelSelect`` removed in v2.5.4 — the ``flameLevelHLSelect``
# config key is rejected by F2 Ultra UV firmware ``40.130.021.00.ht2``
# with ``code 1: failed``. No V2-firmware build observed so far accepts
# it, so the entity is dropped entirely rather than gated. The
# ``flame_level_hl`` field on ``XtoolDeviceState`` is kept in case
# future firmware exposes it via a config GET.


# ``WSV2PurifierSpeedSelect`` migrated to the Purifier accessory
# child device — its write path (``ext_purifier`` peripheral) lives
# now in ``protocols/accessories/purifier.py`` as a ``write_action``
# on the Purifier definition's ``speed_select`` entity spec.


# --- Light --------------------------------------------------------------


class _WSV2FillLightBase(XtoolEntity, LightEntity, RestoreEntity):
    """Base for fill-light entities on V2 firmware.

    F-family V2 firmware exposes ``front`` and ``back`` channels
    independently (``fillLightBrightFront`` / ``fillLightBrightBack``
    in the ``/device/config`` push). Single-channel models keep one
    light; dual-channel models surface one entity per channel and
    each PUT preserves the other channel's previous value.
    """

    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    # Subclasses set these.
    _channel: str = ""          # "front" or "back"
    _state_attr: str = ""       # "fill_light_a" / "fill_light_b"
    _other_state_attr: str = "" # "fill_light_b" / "fill_light_a"
    _other_channel: str = ""    # "back" / "front"

    @property
    def is_on(self) -> bool | None:
        d = self.coordinator.data
        if d is None:
            return None
        return (getattr(d, self._state_attr) or 0) > 0

    @property
    def brightness(self) -> int | None:
        d = self.coordinator.data
        if d is None:
            return None
        # WS-V2 firmware exposes ``fillLightBright*`` on the 0-255
        # scale natively. Some F-series bundles apply a
        # ``(device-20)*99/235+1`` offset transform for their
        # slider display; we mirror it here so the HA slider
        # percentage matches Studio's percentage (Issue #4
        # v2.7.1 retest datapoints on GS009-CLASS-4). Models
        # without the offset (``fill_light_device_min=0``, e.g.
        # F1 Lite / F2 / M2) keep linear passthrough.
        return _fill_light_device_to_ha(
            int(getattr(d, self._state_attr) or 0),
            self.coordinator.model.fill_light_device_min,
        )

    def _other_value(self) -> int:
        d = self.coordinator.data
        if d is None:
            return 0
        return getattr(d, self._other_state_attr) or 0

    # Studio writes fill-light brightness via the *config* surface,
    # not the peripheral surface. The peripheral PUT used to be
    # accepted by the firmware but never updated the persistent
    # config — successive polls reverted to the cached value. The
    # config-blob keys below land cleanly on F2 family V2 firmware
    # (Issue #4 retest captures, v2.5.7 fix).
    _config_key: str = ""           # e.g. "fillLightBrightFront"
    _other_config_key: str = ""     # e.g. "fillLightBrightBack"

    # The device value the light last had while on: turning it on
    # without a brightness goes back to it, as a light does. The
    # laser keeps none (off is brightness 0), so it is kept here, and
    # across restarts. Full brightness until one is seen.
    _last_on: int | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        value = extra.as_dict().get("last_on") if extra is not None else None
        if isinstance(value, int) and value > 0:
            self._last_on = value

    @property
    def extra_restore_state_data(self) -> _LastBrightness:
        return _LastBrightness(self._last_on)

    @callback
    def _handle_coordinator_update(self) -> None:
        d = self.coordinator.data
        value = getattr(d, self._state_attr, None) if d is not None else None
        if isinstance(value, int) and value > 0:
            self._last_on = value
        super()._handle_coordinator_update()

    def _turn_on_value(self, kwargs: dict[str, Any]) -> int:
        """The device value to turn on at: the brightness asked, or the last one."""
        if ATTR_BRIGHTNESS not in kwargs and self._last_on:
            return self._last_on
        return _fill_light_ha_to_device(
            int(kwargs.get(ATTR_BRIGHTNESS, BRIGHTNESS_HA_MAX)),
            self.coordinator.model.fill_light_device_min,
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        device_value = self._turn_on_value(kwargs)
        await self.coordinator.async_write(
            {self._state_attr: device_value},
            self.coordinator.protocol.set_config(self._config_key, device_value),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {self._state_attr: 0},
            self.coordinator.protocol.set_config(self._config_key, 0),
        )


class _LastBrightness(ExtraStoredData):
    """A fill light's last brightness, kept across restarts."""

    def __init__(self, value: int | None) -> None:
        self.value = value

    def as_dict(self) -> dict[str, Any]:
        return {"last_on": self.value}


def _js_round(value: float) -> int:
    """Round half up, as Studio's ``Math.round`` does."""
    return math.floor(value + 0.5)


def _fill_light_ha_to_device(ha_brightness: int, device_min: int) -> int:
    """Map HA brightness (0-255) to the device value.

    ``device_min`` = 0 (default) means the firmware accepts the raw
    0-255 HA value 1:1. ``device_min`` > 0 (F-series V2 bundles) uses
    Studio's transform: Studio shows a 1-100 percentage ``p`` and
    writes ``round((p - 1) * (255 - device_min) / 99 + device_min)``.
    HA brightness is first rounded to the percentage HA shows, so a
    value set in HA reads back in Studio as the same percentage.
    """
    if device_min <= 0:
        return max(0, min(255, ha_brightness))
    if ha_brightness <= 0:
        return 0
    percent = max(1, min(100, _js_round(ha_brightness * 100 / 255)))
    return _js_round((percent - 1) * (255 - device_min) / 99 + device_min)


def _fill_light_device_to_ha(device_value: int, device_min: int) -> int:
    """Inverse of :func:`_fill_light_ha_to_device`.

    For ``device_min`` > 0 this first computes Studio's percentage,
    ``round((device - device_min) * 99 / (255 - device_min) + 1)``,
    and returns the HA brightness that shows as that percentage.
    """
    if device_min <= 0:
        return max(0, min(255, device_value))
    if device_value <= 0:
        return 0
    percent = max(1, min(100, _js_round((device_value - device_min) * 99 / (255 - device_min) + 1)))
    return max(1, min(255, _js_round(percent * 255 / 100)))


class WSV2FillLight(_WSV2FillLightBase):
    """Single fill-light entity — used when the model has only one
    fill-light channel (or where surfacing two entities would be UX
    noise). Writes both ``fillLightBrightFront`` and
    ``fillLightBrightBack`` to the same value, mirroring Studio's
    single-slider UX, or ``set_fill_light_bri`` on models that keep one
    ``fillLightBrightness``.
    """

    _attr_translation_key = "fill_light"
    _attr_icon = "mdi:dome-light"
    _channel = "front"
    _state_attr = "fill_light_a"
    _other_state_attr = "fill_light_b"
    _other_channel = "back"
    _config_key = "fillLightBrightFront"
    _other_config_key = "fillLightBrightBack"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("fill_light")

    async def _write_both(self, device_value: int) -> None:
        protocol = self.coordinator.protocol
        if self.coordinator.model.has_fill_light_bri:
            await protocol.set_fill_light_bri(device_value)
            return
        await protocol.set_config("fillLightBrightFront", device_value)
        await protocol.set_config("fillLightBrightBack", device_value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        device_value = self._turn_on_value(kwargs)
        await self.coordinator.async_write(
            {"fill_light_a": device_value, "fill_light_b": device_value},
            self._write_both(device_value),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(
            {"fill_light_a": 0, "fill_light_b": 0}, self._write_both(0),
        )


class WSV2FillLightFront(_WSV2FillLightBase):
    """Front fill-light channel — F-family V2 firmware."""

    _attr_translation_key = "fill_light_front"
    _attr_icon = "mdi:page-layout-footer"
    _channel = "front"
    _state_attr = "fill_light_a"
    _other_state_attr = "fill_light_b"
    _other_channel = "back"
    _config_key = "fillLightBrightFront"
    _other_config_key = "fillLightBrightBack"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("fill_light_front")


class WSV2FillLightBack(_WSV2FillLightBase):
    """Back fill-light channel — F-family V2 firmware."""

    _attr_translation_key = "fill_light_back"
    _attr_icon = "mdi:page-layout-header"
    _channel = "back"
    _state_attr = "fill_light_b"
    _other_state_attr = "fill_light_a"
    _other_channel = "front"
    _config_key = "fillLightBrightBack"
    _other_config_key = "fillLightBrightFront"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("fill_light_back")


class WSV2NamedFillLight(XtoolEntity, LightEntity, RestoreEntity):
    """One of the fill lights set by name (X1: left, right, near).

    Shows the laser's own value as a percentage of ``full`` (the device
    value at 100 %) and sets at most ``highest``, the brightest Studio
    sets (the close-up light: 50 %).
    """

    _attr_color_mode = ColorMode.BRIGHTNESS
    _attr_supported_color_modes = {ColorMode.BRIGHTNESS}

    # The names the P2's three lights have (close, right, left)
    _TRANSLATION_KEYS = {"near": "fill_light_1", "right": "fill_light_2", "left": "fill_light_3"}

    def __init__(
        self, coordinator: XtoolCoordinator, name: str, full: int, highest: int,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"fill_light_{name}")
        self._attr_translation_key = self._TRANSLATION_KEYS[name]
        self._light = name
        self._state_attr = f"fill_light_{name}"
        self._full = full
        self._highest = highest
        # The value it last had while on, as _WSV2FillLightBase keeps it
        self._last_on: int | None = None

    def _value(self) -> int | None:
        d = self.coordinator.data
        return None if d is None else getattr(d, self._state_attr)

    @property
    def is_on(self) -> bool | None:
        value = self._value()
        return None if value is None else value > 0

    @property
    def brightness(self) -> int | None:
        value = self._value()
        if value is None:
            return None
        return max(0, min(255, _js_round(value * 255 / self._full)))

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        value = extra.as_dict().get("last_on") if extra is not None else None
        if isinstance(value, int) and value > 0:
            self._last_on = value

    @property
    def extra_restore_state_data(self) -> _LastBrightness:
        return _LastBrightness(self._last_on)

    @callback
    def _handle_coordinator_update(self) -> None:
        value = self._value()
        if isinstance(value, int) and value > 0:
            self._last_on = value
        super()._handle_coordinator_update()

    async def _write(self, value: int) -> None:
        await self.coordinator.async_write(
            {self._state_attr: value},
            self.coordinator.protocol.set_named_fill_light(self._light, value),
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_BRIGHTNESS in kwargs:
            value = _js_round(int(kwargs[ATTR_BRIGHTNESS]) * self._full / 255)
        else:
            value = self._last_on or self._highest
        await self._write(max(1, min(self._highest, value)))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(0)


# --- Buttons ------------------------------------------------------------


class _WSV2Button(XtoolEntity, ButtonEntity):
    """Generic V2 button — overridden subclasses define ``_action()``."""

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        icon: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = key
        if icon is not None:
            self._attr_icon = icon

    async def _action(self) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        await self._action()


class WSV2Autofocus(_WSV2Button):
    """Autofocus, as Studio's button and the laser's own button.

    Refused whenever Studio would refuse it (as Focus height moves).
    """

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "autofocus", "mdi:image-filter-center-focus")

    async def _action(self) -> None:
        protocol = self.coordinator.protocol
        reason = protocol.focus_refusal()
        if reason is not None:
            raise HomeAssistantError(f"Autofocus not started: {reason}")
        await protocol.autofocus()


class WSV2PauseJob(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "pause_job", "mdi:pause")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_processing_state("pause")


class WSV2ResumeJob(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "resume_job", "mdi:play")

    async def _action(self) -> None:
        # Studio's bundle resumes a paused job by re-issuing
        # ``action=start`` against ``/v1/processing/state``; there is
        # no separate ``resume`` verb.
        await self.coordinator.protocol.set_processing_state("start")


class WSV2CancelJob(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "cancel_job", "mdi:stop")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_processing_state("stop")


class WSV2ReconnectBluetoothAccessories(_WSV2Button):
    """Studio's accessory window, for paired accessories the laser no longer reaches.

    Available only while one is not connected.
    """

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "reconnect_bluetooth_accessories", "mdi:bluetooth-connect")

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return super().available and bool(data and data.bluetooth_accessories_disconnected)

    async def _action(self) -> None:
        missing, connected = await self.coordinator.protocol.reconnect_bluetooth_accessories()
        await self.coordinator.async_request_refresh()
        if not missing:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bluetooth_accessories_connected",
            )
        if connected < missing:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="bluetooth_accessory_not_found",
            )


class WSV2HomeAll(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "home_all", "mdi:home-floor-0")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_peripheral(
            "laser_head", action="home_all",
        )


class WSV2HomeXY(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "home_xy", "mdi:home")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_peripheral(
            "laser_head", action="home_xy",
        )


class WSV2HomeZ(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "home_z", "mdi:axis-z-arrow")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_peripheral(
            "laser_head", action="home_z",
        )


class WSV2HomeLaser(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "home_laser_head", "mdi:crosshairs")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_peripheral(
            "laser_head", action="move_to", x=0, y=0,
        )


class WSV2FeederRelease(_WSV2Button):
    """Studio's Release material: the feeder lets go of the material.

    Refused, as in Studio, unless a feeder is fitted and the laser is idle.
    """

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "feeder_release", "mdi:arrow-collapse-up")

    async def _action(self) -> None:
        protocol = self.coordinator.protocol
        reason = protocol.feeder_refusal()
        if reason is not None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key=reason)
        await protocol.feeder_release()


class WSV2MeasureDistance(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "measure_distance", "mdi:ruler")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_peripheral(
            "ir_measure_distance", action="measure",
        )


class WSV2Reboot(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "reboot", "mdi:restart")

    async def _action(self) -> None:
        await self.coordinator.protocol.set_config("reboot", 1)


class WSV2SyncTime(_WSV2Button):
    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "time_sync", "mdi:clock-time-eight")

    async def _action(self) -> None:
        # Send local time as Unix milliseconds.
        ms = int(dt_util.utcnow().timestamp() * 1000)
        await self.coordinator.protocol.set_config("setTime", ms)


# --- Cameras ------------------------------------------------------------


# English names of the cameras; the device page shows the translated
# ones (``device`` in translations/en.json).
CAMERA_LABELS: dict[str, str] = {
    "main": "Main camera",
    "deep": "Deep camera",
    "overview": "Overview camera",
    "closeup": "Close camera",
    "far": "Global camera",
    "near": "Local camera",
    "side": "Side camera",
}


def _camera_has_own_device(coordinator: XtoolCoordinator, camera_name: str) -> bool:
    """Each camera of a model with several gets its own device.

    A single camera stays on the laser's device page.
    """
    names = coordinator.model.camera_names if coordinator.model.has_camera else ()
    return len(names) > 1 and camera_name in names


def _laser_name(coordinator: XtoolCoordinator) -> str:
    """The laser's name as the device page shows it (the user's, if renamed)."""
    device_id = getattr(coordinator, "laser_device_id", None)
    hass = getattr(coordinator, "hass", None)
    if device_id and hass is not None:
        device = dr.async_get(hass).async_get(device_id)
        if device is not None and (device.name_by_user or device.name):
            return device.name_by_user or device.name
    return coordinator.device_name


def _camera_device_info(coordinator: XtoolCoordinator, camera_name: str) -> DeviceInfo:
    """Device of one camera, connected to the laser.

    Its name is the laser's name and the camera's, so entity IDs stay
    as they were on the laser (``camera.<laser>_main_camera``).
    """
    from ..accessories.entities import _via_device_info

    label = CAMERA_LABELS.get(camera_name, f"{camera_name.capitalize()} camera")
    laser = _laser_name(coordinator)
    return DeviceInfo(
        identifiers={(DOMAIN, f"{coordinator.serial_number}:camera_{camera_name}")},
        **_via_device_info(coordinator),
        name=f"{laser} {label}",
        translation_key=f"camera_{camera_name}",
        translation_placeholders={"laser": laser},
        manufacturer="xTool",
        model=f"{coordinator.model.name} {label}",
    )


class _CameraDeviceEntity(XtoolEntity):
    """An entity on a camera's own device (when the camera has one)."""

    _device_camera: str | None = None

    def _use_camera_device(self, camera_name: str) -> bool:
        if _camera_has_own_device(self.coordinator, camera_name):
            self._device_camera = camera_name
            return True
        return False

    @property
    def device_info(self) -> DeviceInfo:
        if self._device_camera is None:
            return super().device_info
        return _camera_device_info(self.coordinator, self._device_camera)


PERSPECTIVE_UNCORRECTED = "uncorrected"
PERSPECTIVE_ROTATED = "rotated"
PERSPECTIVE_STRAIGHTENED = "straightened"
PERSPECTIVE_OPTIONS = [
    PERSPECTIVE_UNCORRECTED, PERSPECTIVE_ROTATED, PERSPECTIVE_STRAIGHTENED,
]


def _perspective_settings(coordinator: XtoolCoordinator) -> dict[str, str]:
    """Perspective option by camera name (default Straightened)."""
    settings = getattr(coordinator, "_camera_perspective", None)
    if settings is None:
        settings = {}
        coordinator._camera_perspective = settings
    return settings


class _WSV2CameraPerspectiveSelect(_CameraDeviceEntity, SelectEntity, RestoreEntity):
    """How a camera that looks at the bed at an angle is shown.

    Uncorrected: the photo as the camera takes it. Rotated: turned
    upright. Straightened (the default): turned upright and its
    perspective corrected, so a flat surface looks straight and square
    from above.
    Kept by Home Assistant; the laser is not involved.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "perspective"
    _attr_options = PERSPECTIVE_OPTIONS

    def __init__(
        self, coordinator: XtoolCoordinator, camera_key: str, camera_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._set_unique_id(f"{camera_key}_perspective")
        self._use_camera_device(camera_name)
        self._camera_name = camera_name
        self._attr_current_option = PERSPECTIVE_STRAIGHTENED

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in PERSPECTIVE_OPTIONS:
            self._attr_current_option = last.state
        _perspective_settings(self.coordinator)[self._camera_name] = (
            self._attr_current_option
        )

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        _perspective_settings(self.coordinator)[self._camera_name] = option
        self.async_write_ha_state()
        camera = _thumbnail_registry(self.coordinator).cameras.get(self._camera_name)
        if camera is not None:
            await camera.refresh_picture()


class _ThumbnailRegistry:
    """Links each camera with its thumbnail refresh number entity."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}
        self.cameras: dict[str, Any] = {}


def _thumbnail_registry(coordinator: XtoolCoordinator) -> _ThumbnailRegistry:
    registry = getattr(coordinator, "_camera_thumbnails", None)
    if registry is None:
        registry = _ThumbnailRegistry()
        coordinator._camera_thumbnails = registry
    return registry


class _WSV2CameraThumbnailRefresh(_CameraDeviceEntity, RestoreNumber):
    """How often a camera's thumbnail refreshes on the device page.

    Every refresh is a new camera state (a new access token in the
    picture URL), which every open Home Assistant screen receives,
    and one photo from the laser for each screen showing the picture.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value = THUMBNAIL_REFRESH_MIN
    _attr_native_max_value = THUMBNAIL_REFRESH_MAX
    _attr_native_step = THUMBNAIL_REFRESH_STEP
    _attr_icon = "mdi:image-refresh"

    def __init__(
        self, coordinator: XtoolCoordinator, camera_key: str, camera_name: str,
    ) -> None:
        super().__init__(coordinator)
        key = f"{camera_key}_thumbnail_refresh"
        self._set_unique_id(key)
        # On the camera's own device the name needs no camera in it.
        self._attr_translation_key = (
            "thumbnail_refresh" if self._use_camera_device(camera_name) else key
        )
        self._camera_name = camera_name
        self._attr_native_value = THUMBNAIL_REFRESH_DEFAULT

    @property
    def available(self) -> bool:
        # A setting of Home Assistant itself; it does not need the laser.
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._apply(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self._apply(value)
        self.async_write_ha_state()

    def _apply(self, value: float) -> None:
        value = min(max(float(value), THUMBNAIL_REFRESH_MIN), THUMBNAIL_REFRESH_MAX)
        self._attr_native_value = value
        thumbnails = _thumbnail_registry(self.coordinator)
        thumbnails.seconds[self._camera_name] = value
        camera = thumbnails.cameras.get(self._camera_name)
        if camera is not None:
            camera.set_thumbnail_refresh(value)


def _camera_keys(coordinator: XtoolCoordinator) -> list[tuple[str, str]]:
    """``(entity key, camera name)`` for each camera of the model."""
    if not coordinator.model.has_camera:
        return []
    names = coordinator.model.camera_names
    is_single = len(names) == 1
    return [(f"camera{'' if is_single else '_' + name}", name) for name in names]


# The main camera's crop (millimetres): key, default, min, max, icon.
# A width or height of 0 shows the whole photo across or down.
CROP_MIN_SIDE = 20.0
CAMERA_VIEW_SETTINGS: tuple[tuple[str, float, float, float, str], ...] = (
    ("width", CALIBRATED_AREA_MM, 0, 460, "mdi:arrow-expand-horizontal"),
    ("height", CALIBRATED_AREA_MM, 0, 460, "mdi:arrow-expand-vertical"),
    ("center_x", 0, -200, 200, "mdi:format-horizontal-align-center"),
    ("center_y", 0, -200, 200, "mdi:format-vertical-align-center"),
)


def _calibration_spec(
    coordinator: XtoolCoordinator, camera_name: str,
) -> tuple[str | None, float | None, tuple[float, float]] | None:
    """``(file name, pixels per mm, area in mm)`` of a calibrated camera.

    None for a camera without a calibration. The main camera's file and
    area are the F2 Ultra UV's (``global_calib.json``, 200 mm).
    """
    model = coordinator.model
    for name, file_name, pixels_per_mm, area in getattr(model, "camera_calibrations", ()) or ():
        if name == camera_name:
            return file_name, pixels_per_mm, area
    if camera_name == "main" and getattr(model, "has_camera_calibration", False):
        return None, None, (CALIBRATED_AREA_MM, CALIBRATED_AREA_MM)
    return None


def _crop_from_origin(coordinator: XtoolCoordinator, camera_name: str) -> bool:
    """Whether a camera's crop centre is measured from its calibrated
    area's origin (the laser's home on a P2) instead of its centre."""
    return camera_name in (getattr(coordinator.model, "camera_crop_from_origin", ()) or ())


def _crop_settings(
    coordinator: XtoolCoordinator, camera_name: str,
) -> tuple[tuple[str, float, float, float, str], ...]:
    """A calibrated camera's crop rows (see ``CAMERA_VIEW_SETTINGS``).

    The default is the calibrated area; a side may grow to half as much
    again, and the centre may move half the area each way.
    """
    if camera_name == "main":
        return CAMERA_VIEW_SETTINGS
    spec = _calibration_spec(coordinator, camera_name)
    width, height = spec[2] if spec else (CALIBRATED_AREA_MM, CALIBRATED_AREA_MM)
    if _crop_from_origin(coordinator, camera_name):
        return (
            ("width", width, 0, round(width * 1.5), "mdi:arrow-expand-horizontal"),
            ("height", height, 0, round(height * 1.5), "mdi:arrow-expand-vertical"),
            ("center_x", width / 2, 0, width, "mdi:format-horizontal-align-center"),
            ("center_y", height / 2, 0, height, "mdi:format-vertical-align-center"),
        )
    return (
        ("width", width, 0, round(width * 1.5), "mdi:arrow-expand-horizontal"),
        ("height", height, 0, round(height * 1.5), "mdi:arrow-expand-vertical"),
        ("center_x", 0, -round(width / 2), round(width / 2), "mdi:format-horizontal-align-center"),
        ("center_y", 0, -round(height / 2), round(height / 2), "mdi:format-vertical-align-center"),
    )


def _camera_view_values(
    coordinator: XtoolCoordinator, camera_name: str = "main",
) -> dict[str, float]:
    views = getattr(coordinator, "_camera_views", None)
    if views is None:
        views = {}
        coordinator._camera_views = views
    values = views.get(camera_name)
    if values is None:
        values = {key: spec[0] for key, *spec in _crop_settings(coordinator, camera_name)}
        views[camera_name] = values
    return values


def _camera_view(coordinator: XtoolCoordinator, camera_name: str = "main") -> CameraView:
    v = _camera_view_values(coordinator, camera_name)
    return CameraView(v["width"], v["height"], v["center_x"], v["center_y"])


def _clamp_crop(
    setting: str, value: float,
    settings: tuple[tuple[str, float, float, float, str], ...] = CAMERA_VIEW_SETTINGS,
) -> float:
    """A crop value within its limits (a side of 0 means the whole photo)."""
    _, minimum, maximum, _ = next(
        spec for key, *spec in settings if key == setting
    )
    value = min(max(float(value), minimum), maximum)
    if setting in ("width", "height") and 0 < value < CROP_MIN_SIDE:
        value = CROP_MIN_SIDE
    return value


def _crop_numbers(coordinator: XtoolCoordinator, camera_name: str = "main") -> dict[str, Any]:
    """A camera's crop number entities, by setting."""
    numbers = getattr(coordinator, "_camera_crop_numbers", None)
    if numbers is None:
        numbers = {}
        coordinator._camera_crop_numbers = numbers
    return numbers.setdefault(camera_name, {})


class _WSV2CameraViewNumber(_CameraDeviceEntity, RestoreNumber):
    """Part of the work surface a straightened camera shows (mm).

    Width and height set the area (and so the picture's shape); 0 shows
    the whole photo that way. The centre moves the area from the centre
    of the calibrated area (X right, Y down). Kept by Home Assistant;
    the laser is not involved.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfLength.MILLIMETERS
    _attr_native_step = 1

    def __init__(
        self, coordinator: XtoolCoordinator, setting: str,
        default: float, minimum: float, maximum: float, icon: str,
        camera_name: str = "main",
    ) -> None:  # one row of the camera's crop settings
        super().__init__(coordinator)
        # The unique ID keeps its first name ("view"), so settings and
        # history stay.
        self._set_unique_id(f"camera_{camera_name}_view_{setting}")
        own_device = self._use_camera_device(camera_name)
        self._attr_translation_key = (
            f"crop_{setting}" if own_device else f"camera_main_crop_{setting}"
        )
        self._attr_icon = icon
        self._setting = setting
        self._camera_name = camera_name
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_value = default

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        _crop_numbers(self.coordinator, self._camera_name)[self._setting] = self
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._apply(last.native_value)

    async def async_will_remove_from_hass(self) -> None:
        _crop_numbers(self.coordinator, self._camera_name).pop(self._setting, None)
        await super().async_will_remove_from_hass()

    async def async_set_native_value(self, value: float) -> None:
        self.set_crop(value)
        camera = _thumbnail_registry(self.coordinator).cameras.get(self._camera_name)
        if camera is not None:
            # Show the new crop now, not at the next thumbnail refresh.
            await camera.refresh_picture()

    @callback
    def set_crop(self, value: float) -> None:
        """Store a new value and show it (the picture is not refreshed)."""
        self._apply(value)
        self.async_write_ha_state()

    def _apply(self, value: float) -> None:
        value = _clamp_crop(
            self._setting, value, _crop_settings(self.coordinator, self._camera_name),
        )
        self._attr_native_value = value
        _camera_view_values(self.coordinator, self._camera_name)[self._setting] = value


class _WSV2Camera(_CameraDeviceEntity, Camera):
    """V2 camera: one entity per lens, built from still photos.

    These lasers have no live video (the firmware answers
    ``/v1/platform/camera/live`` with "camera disabled", and Studio
    only takes photos), so both the still image
    (``async_camera_image``) and the live view
    (``handle_async_mjpeg_stream``, a multipart MJPEG stream) come from
    ``/v1/camera/snap?name=<n>``. Both share one photo cache, so
    thumbnails and live viewers do not each ask the laser.

    The state is Streaming only while a live view is open, and Idle
    otherwise.

    On a model with ``has_live_video`` (X1, P3) the camera also offers
    Home Assistant's stream (HLS / WebRTC): its ``stream_source`` is the
    laser's own H.264 on a local port (:mod:`.live_video`), repackaged
    by the stream integration and go2rtc, not decoded here.
    """

    _camera_name: str = ""
    # Set while the camera changes its own token; a class attribute,
    # because Camera.__init__ already calls async_update_token
    _rotating = False

    def __init__(
        self,
        coordinator: XtoolCoordinator,
        key: str,
        camera_name: str,
        icon: str | None = None,
        translation_key: str | None = None,
    ) -> None:
        XtoolEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._set_unique_id(f"{key}")
        self._attr_translation_key = translation_key or key
        if self._use_camera_device(camera_name):
            # The camera is its device: it takes the device's name.
            self._attr_name = None
        self._camera_name = camera_name
        if icon is not None:
            self._attr_icon = icon
        self._last_snapshot: bytes | None = None
        # The last photo as the laser took it, before straightening
        self._last_photo: bytes | None = None
        self._last_snapshot_time = dt_util.utcnow() - MAX_SNAPSHOT_AGE
        self._live_viewers = 0
        self._live_source: LiveStreamSource | None = None
        live_names = dict(coordinator.model.live_video_names)
        live_name = live_names.get(camera_name, None if live_names else camera_name)
        self._live_name = live_name
        if coordinator.model.has_live_video and live_name is not None:
            protocol = coordinator.protocol
            self._live_source = LiveStreamSource(
                lambda: protocol.live_video(live_name), f"{camera_name} camera",
                self._stream_readers_changed, self._live_taken_over,
            )
            self._attr_supported_features = CameraEntityFeature.STREAM
            # The laser's H.264 has no timestamps of its own
            self.stream_options = {"use_wallclock_as_timestamps": True}
        self._thumbnail_seconds: float = THUMBNAIL_REFRESH_DEFAULT
        self._cancel_thumbnail_timer: Any = None
        # Straighten photos with the laser's calibration grid (cameras
        # of models that store one).
        self._calibration_spec = _calibration_spec(coordinator, camera_name)
        self._uses_calibration = self._calibration_spec is not None
        self._calibration: CameraCalibration | None = None
        self._calibration_next_try = 0.0
        # Fixed perspective of a camera that looks at the bed at an angle.
        self._perspective = next(
            (
                spec[1:]
                for spec in getattr(coordinator.model, "camera_perspectives", ()) or ()
                if spec[0] == camera_name
            ),
            None,
        )
        # The quarter turns that always set the camera upright.
        self._quarter_turns = next(
            (
                spec[1]
                for spec in getattr(coordinator.model, "camera_quarter_turns", ()) or ()
                if spec[0] == camera_name
            ),
            0,
        )
        # The turn that sets the camera upright without the perspective.
        self._rotation = next(
            (
                spec[1]
                for spec in getattr(coordinator.model, "camera_rotations", ()) or ()
                if spec[0] == camera_name
            ),
            None,
        )

    # When the last photo finished (monotonic seconds)
    _snapshot_done = float("-inf")
    # The photo a picture request started without waiting for it
    _background_photo: asyncio.Task[bytes | None] | None = None
    # Time from the start of one live-view frame to the next
    _live_frame_interval = LIVE_FRAME_INTERVAL

    @property
    def is_streaming(self) -> bool:
        return self._live_viewers > 0 or bool(self._live_source and self._live_source.readers)

    @property
    def use_stream_for_stills(self) -> bool:
        """A camera without a photo route shows a frame of its video, but
        only while no other camera is live: a still starts the stream, which
        would take the video over from the camera being watched."""
        if self._camera_name not in self.coordinator.model.camera_stills_from_live:
            return False
        return self.coordinator.protocol.live_camera in (None, self._live_name)

    async def stream_source(self) -> str | None:
        if self._live_source is None:
            return None
        return await self._live_source.url()

    def _stream_readers_changed(self) -> None:
        if self.hass is not None:
            self.async_write_ha_state()

    def _live_taken_over(self) -> None:
        """Another camera went live: stop this one's stream, so Home
        Assistant does not keep opening it again. Opening it again
        takes the laser's video back."""
        if self.stream is not None and self.hass is not None:
            self.hass.async_create_task(self.stream.stop(), f"xTool {self._camera_name} stream stop")

    async def _corrected(self, image: bytes) -> bytes:
        """Return the photo straightened, as the model needs."""
        if not self._uses_calibration:
            if self._quarter_turns and self.hass is not None:
                try:
                    return await self.hass.async_add_executor_job(
                        turn_image, image, self._quarter_turns,
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug(
                        "V2 camera %s: turning the photo failed: %s",
                        self._camera_name, err,
                    )
                    return image
            if self._perspective is None or self.hass is None:
                return image
            option = _perspective_settings(self.coordinator).get(
                self._camera_name, PERSPECTIVE_STRAIGHTENED,
            )
            if option == PERSPECTIVE_UNCORRECTED:
                return image
            try:
                if option == PERSPECTIVE_ROTATED:
                    if self._rotation is None:
                        return image
                    return await self.hass.async_add_executor_job(
                        rotate_image, image, self._rotation,
                    )
                return await self.hass.async_add_executor_job(
                    perspective_image, image, *self._perspective,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug(
                    "V2 camera %s: perspective correction failed: %s",
                    self._camera_name, err,
                )
                return image
        if self._calibration is None and time.monotonic() >= self._calibration_next_try:
            file_name, pixels_per_mm, _ = self._calibration_spec
            protocol = self.coordinator.protocol
            raw = await (
                protocol.camera_calibration_file(file_name)
                if file_name else protocol.camera_calibration_file()
            )
            self._calibration = parse_calibration(raw, pixels_per_mm) if raw else None
            if self._calibration is None:
                _LOGGER.debug(
                    "V2 camera %s: no usable calibration; showing raw photos",
                    self._camera_name,
                )
                self._calibration_next_try = time.monotonic() + CALIBRATION_RETRY
        if self._calibration is None or self.hass is None:
            return image
        try:
            return await self.hass.async_add_executor_job(
                partial(correct_image, image, self._calibration, **self._correction()),
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug(
                "V2 camera %s: correction failed: %s", self._camera_name, err,
            )
            return image

    def _correction(self) -> dict[str, Any]:
        """How to straighten the next photo (``correct_image`` arguments)."""
        view = _camera_view(self.coordinator, self._camera_name)
        if _crop_from_origin(self.coordinator, self._camera_name) and self._calibration:
            # correct_image measures the centre from the area's centre
            view = CameraView(
                view.width_mm, view.height_mm,
                view.center_x_mm - self._calibration.area_mm / 2,
                view.center_y_mm - self._calibration.area_h_mm / 2,
            )
        return {"view": view}

    @callback
    def async_update_token(self) -> None:
        """Change the access token only on this camera's own schedule.

        Home Assistant calls this every 5 minutes; the thumbnail
        refresh interval decides instead. Without a change, HA's
        following state write sends nothing.
        """
        if self.access_tokens and not self._rotating:
            return
        super().async_update_token()

    async def _refresh_thumbnail(
        self, _now: Any = None, max_age: timedelta = MIN_SNAPSHOT_INTERVAL,
    ) -> None:
        # Take the new photo before changing the token: the picture
        # request that follows the new state is then answered from the
        # cache at once, so the thumbnail does not go blank while the
        # laser takes a photo.
        await self._image(max_age)
        self._rotating = True
        try:
            self.async_update_token()
        finally:
            self._rotating = False
        self.async_write_ha_state()

    async def refresh_picture(self) -> None:
        """Take a new photo now and refresh the picture (after a crop change)."""
        await self._refresh_thumbnail(max_age=timedelta(0))

    @property
    def supports_crop(self) -> bool:
        return self._uses_calibration

    @property
    def crop_limits(self) -> dict[str, tuple[float, float]]:
        """The allowed (minimum, maximum) of each crop setting, in mm.

        These are the limits of this camera's own crop numbers.
        """
        return {
            key: (minimum, maximum)
            for key, _default, minimum, maximum, _icon in _crop_settings(
                self.coordinator, self._camera_name,
            )
        }

    async def async_set_crop(
        self,
        width: float | None = None,
        height: float | None = None,
        center_x: float | None = None,
        center_y: float | None = None,
    ) -> None:
        """Set the crop numbers given (mm), then refresh the picture once."""
        numbers = _crop_numbers(self.coordinator, self._camera_name)
        settings = _crop_settings(self.coordinator, self._camera_name)
        values = {
            "width": width, "height": height,
            "center_x": center_x, "center_y": center_y,
        }
        for setting, value in values.items():
            if value is None:
                continue
            number = numbers.get(setting)
            if number is not None:
                number.set_crop(value)
            else:  # the number entity is disabled
                _camera_view_values(self.coordinator, self._camera_name)[setting] = (
                    _clamp_crop(setting, value, settings)
                )
        await self.refresh_picture()

    @callback
    def set_thumbnail_refresh(self, seconds: float) -> None:
        """Start (or restart) the thumbnail refresh timer."""
        if self._cancel_thumbnail_timer is not None:
            self._cancel_thumbnail_timer()
            self._cancel_thumbnail_timer = None
        self._thumbnail_seconds = seconds
        if self.hass is None:
            return
        self._cancel_thumbnail_timer = async_track_time_interval(
            self.hass, self._refresh_thumbnail, timedelta(seconds=seconds),
            name=f"xTool {self._camera_name} thumbnail refresh",
            # Stop when Home Assistant stops: a photo every few seconds
            # keeps adding tasks, and Home Assistant waits for them all
            # before it saves its state and closes
            cancel_on_shutdown=True,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        thumbnails = _thumbnail_registry(self.coordinator)
        thumbnails.cameras[self._camera_name] = self
        self.set_thumbnail_refresh(
            thumbnails.seconds.get(self._camera_name, THUMBNAIL_REFRESH_DEFAULT)
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._cancel_thumbnail_timer is not None:
            self._cancel_thumbnail_timer()
            self._cancel_thumbnail_timer = None
        _thumbnail_registry(self.coordinator).cameras.pop(self._camera_name, None)
        if self._live_source is not None:
            await self._live_source.close()
        await super().async_will_remove_from_hass()

    async def _image(self, max_age: timedelta) -> bytes | None:
        """Return a photo no older than ``max_age``, taking one if needed.

        When a new photo fails, the last one is returned only while it
        is younger than ``MAX_SNAPSHOT_AGE``.
        """
        now = dt_util.utcnow()
        age = now - self._last_snapshot_time
        if self._last_snapshot is not None and age < max_age:
            return self._last_snapshot
        try:
            image = await self.coordinator.protocol.camera_snap(self._camera_name)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("V2 camera %s snap failed: %s", self._camera_name, err)
            image = None
        if image:
            self._last_photo = image
            image = await self._corrected(image)
            self._snapshot_done = time.monotonic()
            # Age counts from when the photo was asked for, so a live
            # view's next frame (one interval later) takes a new photo
            # instead of reusing this one.
            self._last_snapshot = image
            self._last_snapshot_time = now
            return image
        if age < MAX_SNAPSHOT_AGE:
            return self._last_snapshot
        return None

    async def async_camera_image(
        self,
        width: int | None = None,
        height: int | None = None,
    ) -> bytes | None:
        # The picture asked for right after a refresh is the photo that
        # refresh just took, even when taking it took longer than
        # MIN_SNAPSHOT_INTERVAL (its age counts from when it was asked
        # for); otherwise the thumbnail goes black while a new one is taken.
        if (
            self._last_snapshot is not None
            and time.monotonic() - self._snapshot_done < PICTURE_REUSE_SECONDS
        ):
            return self._last_snapshot
        # Dashboard pictures reload every few seconds; they reuse a photo
        # younger than the thumbnail refresh interval, so the refresh
        # alone sets how often the laser takes photos.
        max_age = max(MIN_SNAPSHOT_INTERVAL, timedelta(seconds=self._thumbnail_seconds))
        age = dt_util.utcnow() - self._last_snapshot_time
        if (
            self._last_snapshot is not None
            and max_age <= age < max_age + MAX_SNAPSHOT_AGE
            and self.hass is not None
        ):
            # A photo can take many seconds and the browser gives up on a
            # picture after 10: answer with the last photo now and take
            # the new one meanwhile, for the next reload.
            if self._background_photo is None or self._background_photo.done():
                self._background_photo = self.hass.async_create_background_task(
                    self._image(max_age), f"xTool {self._camera_name} photo",
                )
            return self._last_snapshot
        return await self._image(max_age)

    async def handle_async_mjpeg_stream(
        self, request: web.Request,
    ) -> web.StreamResponse | None:
        """Live view: a multipart MJPEG stream of photos.

        A new frame starts every ``_live_frame_interval`` seconds (or as
        soon as the previous photo arrives, if that took longer).
        """
        frame_interval = self._live_frame_interval
        boundary = "--xtoolframe"
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": (
                    f"multipart/x-mixed-replace; boundary={boundary[2:]}"
                ),
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
            },
        )
        await response.prepare(request)
        # Reuse a photo only when another viewer asked for it during
        # this frame's interval.
        interval = timedelta(seconds=frame_interval / 2)
        self._set_live_viewers(1)
        try:
            while True:
                started = time.monotonic()
                jpeg = await self._image(interval)
                if jpeg:
                    # A viewer that stops reading (for example the iOS
                    # app after its view closes) leaves the write
                    # waiting; end the live view instead.
                    await asyncio.wait_for(
                        response.write(
                            boundary.encode()
                            + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpeg)).encode()
                            + b"\r\n\r\n"
                            + jpeg
                            + b"\r\n"
                        ),
                        timeout=LIVE_WRITE_TIMEOUT,
                    )
                await asyncio.sleep(
                    max(0.0, frame_interval - (time.monotonic() - started))
                )
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        except TimeoutError:
            _LOGGER.debug(
                "V2 camera %s: live viewer stopped reading; ending it",
                self._camera_name,
            )
        finally:
            self._set_live_viewers(-1)
        return response

    def _set_live_viewers(self, change: int) -> None:
        was_streaming = self.is_streaming
        self._live_viewers = max(0, self._live_viewers + change)
        if self.is_streaming != was_streaming and self.hass is not None:
            self.async_write_ha_state()


# --- Firmware update ----------------------------------------------------


class WSV2FirmwareUpdate(XtoolFirmwareUpdate):
    """V2 firmware update — same orchestrator, just a thin name marker."""


# --- Events --------------------------------------------------------------

# V2-specific event-type vocabularies. Job/error sets mostly align
# with the universal XtoolStatus enum but P_EMERGENCY_STOP is V2-only,
# and V2 push events deliver button presses directly (REST polls the
# `last_button_event` peripheral once per cycle, S1/D-series have no
# button push at all — see each family's entities.py for its own list).

WSV2_BUTTON_EVENT_TYPES: tuple[str, ...] = (
    "short_press",
    "long_press",
    "double_press",
)

WSV2_JOB_EVENT_TYPES: tuple[str, ...] = (
    "started",
    "paused",
    "resumed",
    "cancelled",
    "finished",
    "failed",
    "framing_started",
    "framing_finished",
)

WSV2_ERROR_EVENT_TYPES: tuple[str, ...] = (
    "limit",
    "laser_control",
    "laser_module",
    "tilt",
    "moving",
    "emergency_stop",
    "temperature",
    "gyro",
    "laser_head_fault",
    "z_axis_fault",
    "u_axis_fault",
    "conveyor_fault",
    "board_fault",
    "camera_fault",
    "dongle_fault",
    "udisk_fault",
    "machine_lock_md_fault",
)

WSV2_FIRE_WARNING_EVENT_TYPES: tuple[str, ...] = (
    "triggered",
    "cleared",
)


class WSV2ButtonEvent(XtoolEvent):
    """Front-panel button presses (V2 ``/button/status`` push)."""

    _kind = "button"
    _attr_device_class = EventDeviceClass.BUTTON
    _attr_icon = "mdi:gesture-tap-button"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "button", WSV2_BUTTON_EVENT_TYPES)


class WSV2JobEvent(XtoolEvent):
    """Job-lifecycle transitions derived from Status edges + P_* mode pushes."""

    _kind = "job"
    _attr_icon = "mdi:cog-play"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "job", WSV2_JOB_EVENT_TYPES)


class WSV2ErrorEvent(XtoolEvent):
    """Error transitions — Status enum edges + ``EMERGENCY_STOP`` push."""

    _kind = "error"
    _attr_icon = "mdi:alert-circle"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "error", WSV2_ERROR_EVENT_TYPES)


# --- Builders ------------------------------------------------------------


class WSV2CalibrationSensor(XtoolEntity, SensorEntity):
    """When Studio last calibrated the camera, with the stored offsets.

    State: the camera calibration time. Attributes: the Z, focus and
    laser offsets, as the laser stores them (mm; angles in degrees).
    Read only; the integration never changes them.
    """

    entity_description = SensorEntityDescription(
        key="calibration",
        translation_key="calibration",
        icon="mdi:tune-variant",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    )

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("calibration")

    @property
    def native_value(self) -> Any:
        return getattr(self.coordinator.protocol, "calibration_time", None)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        info = getattr(self.coordinator.protocol, "calibration_info", None)
        return dict(info) if info else None


class _WSV2FlameAlarmSwitch(_WSV2ConfigSwitch):
    """Flame alarm, with whether a fire alarm photo is stored.

    ``flame_record`` is Studio's ``flameAlarmRecord``: when it is true,
    Studio offers the photo the laser took at a fire alarm.
    """

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        d = self.coordinator.data
        record = getattr(d, "flame_alarm_record", None) if d is not None else None
        return None if record is None else {"flame_record": record}


class WSV2Connection(XtoolEntity, SensorEntity):
    """How Home Assistant reaches the laser: Ethernet or Wi-Fi.

    From the laser's own interface list (the interface with the address
    in use). Like the controls, it is unavailable while the laser cannot
    be reached: the connection is not known then.
    """

    entity_description = SensorEntityDescription(
        key="connection",
        translation_key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=["ethernet", "wifi"],
        entity_category=EntityCategory.DIAGNOSTIC,
    )

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("connection")

    @property
    def native_value(self) -> str | None:
        d = self.coordinator.data
        return d.connection if d is not None else None


# --- O1 Omni controls ----------------------------------------------------


def _raise_refusal(refusal: tuple[str, dict[str, str]] | None) -> None:
    if refusal is not None:
        key, placeholders = refusal
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders=placeholders or None,
        )


class _DT002JobButton(_WSV2Button):
    """A button of Studio's print page, available while Studio shows it."""

    def __init__(
        self, coordinator: XtoolCoordinator, key: str, icon: str, action: str,
    ) -> None:
        super().__init__(coordinator, key, icon)
        self._job_action = action

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            super().available
            and data is not None
            and getattr(data, f"can_{self._job_action}_job")
        )

    async def _action(self) -> None:
        protocol = self.coordinator.protocol
        _raise_refusal(await protocol.job_precheck(self._job_action))
        await protocol.control_job(self._job_action)


def _dt002_job_buttons(coordinator: XtoolCoordinator) -> list[ButtonEntity]:
    return [
        _DT002JobButton(coordinator, "pause_print", "mdi:pause", "pause"),
        _DT002JobButton(coordinator, "resume_print", "mdi:play", "resume"),
        # A job sent from Studio that waits on the printer
        _DT002JobButton(coordinator, "start_print", "mdi:printer-pos-play", "start"),
        _DT002JobButton(coordinator, "cancel_print", "mdi:stop", "cancel"),
    ]


class _DT002WakeUp(_WSV2Button):
    """Wake the printer from sleep, as Studio does when it connects."""

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator, "wake_up", "mdi:sleep-off")

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            super().available
            and data is not None
            and data.status == XtoolStatus.SLEEPING
        )

    async def _action(self) -> None:
        await self.coordinator.protocol.wake_up()


class _DT002FillLight(XtoolEntity, LightEntity):
    """The O1's fill light: on or off, as Studio switches it."""

    _attr_translation_key = "fill_light"
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("fill_light")

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        return None if data is None else data.fill_light_on

    async def _write(self, on: bool) -> None:
        _raise_refusal(self.coordinator.protocol.fill_light_refusal())
        await self.coordinator.async_write(
            {"fill_light_on": on},
            self.coordinator.protocol.set_fill_light(on),
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(False)


class _DT002AirPurifierSwitch(XtoolEntity, SwitchEntity):
    """The O1's built-in air purifier, as Studio's device panel sets it."""

    _attr_translation_key = "air_purifier"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("air_purifier")

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        return None if data is None else data.air_purifier_on

    async def _write(self, on: bool) -> None:
        await self.coordinator.async_write(
            {"air_purifier_on": on},
            self.coordinator.protocol.set_config(
                "airPurifierSpeed", DT002_AIR_PURIFIER_ON_SPEED if on else 0,
            ),
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write(False)


class _DT002FillLightAutoOff(XtoolEntity, NumberEntity):
    """Minutes until the fill light switches itself off; 0 keeps it on
    (Studio's Always on). Studio offers 1-600 minutes and stores
    seconds."""

    _attr_translation_key = "fill_light_auto_off"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:lightbulb-auto"
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 600
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("fill_light_auto_off")

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None or data.fill_light_auto_off_seconds is None:
            return None
        return round(data.fill_light_auto_off_seconds / 60)

    async def async_set_native_value(self, value: float) -> None:
        _raise_refusal(self.coordinator.protocol.setting_refusal())
        seconds = int(value) * 60
        await self.coordinator.async_write(
            {"fill_light_auto_off_seconds": seconds},
            self.coordinator.protocol.set_config("fillLightAutoOffTime", seconds),
        )


def build_wsv2_sensors(coordinator: XtoolCoordinator) -> list[SensorEntity]:
    entities: list[SensorEntity] = [
        XtoolSensor(coordinator, description)
        for description in WSV2_SENSOR_DESCRIPTIONS
    ]
    for description, flag in _GATED_SENSOR_DESCRIPTIONS:
        if getattr(coordinator.model, flag, False):
            entities.append(XtoolSensor(coordinator, description))
    if getattr(coordinator.model, "has_laser_info", False):
        entities.append(WSV2Connection(coordinator))
    if coordinator.model.has_ink_cartridges:
        entities.extend(_build_dt002_slot_sensors(coordinator))
    if getattr(coordinator.model, "has_laser_info", False):
        entities.append(WSV2CalibrationSensor(coordinator))
    return entities


def build_wsv2_binary_sensors(
    coordinator: XtoolCoordinator,
) -> list[BinarySensorEntity]:
    entities: list[BinarySensorEntity] = []
    model = coordinator.model

    if model.has_lid_sensor or model.has_cover_sensor:
        entities.append(_WSV2CoverSensor(coordinator))
    if model.has_drawer:
        entities.append(
            _bool_sensor_factory(
                "drawer_open", "drawer_open",
                BinarySensorDeviceClass.DOOR,
            )(coordinator)
        )
    if model.has_riser:
        entities.extend([
            _bool_sensor_factory(
                "riser_connected", "riser_base",
                BinarySensorDeviceClass.PLUG, EntityCategory.DIAGNOSTIC,
            )(coordinator),
            _bool_sensor_factory(
                "riser_door_open", "riser_door", BinarySensorDeviceClass.DOOR,
            )(coordinator),
            _bool_sensor_factory("riser_baseplate", "riser_baseplate")(coordinator),
        ])
    if model.has_machine_lock or model.has_safety_key:
        # ``/peripheral/machine_lock`` reports the USB safety-key
        # presence, *not* a lid lock — Studio's transformResult is
        # ``{state:s} => ({UsbKeyLockStatus: s === "on"})``. Render
        # as a PLUG sensor so HA shows "Plugged in" (key present) /
        # "Unplugged" (key removed). The legacy LOCK device class
        # inverted the polarity and made the entity show "Locked"
        # while the laser was idle with the lid open. The
        # translation key stays ``machine_lock`` so the registered
        # unique_id / entity_id stay stable; the display label is
        # updated to "Safety key" in strings + translations.
        entities.append(
            _bool_sensor_factory(
                "machine_lock", "machine_lock",
                BinarySensorDeviceClass.PLUG,
            )(coordinator)
        )
    if model.has_feeder:
        # X1 conveyor feeder. Its sensors are blocked by material
        # (Studio warns "no material" when the rear one clears mid-job).
        entities.extend([
            _bool_sensor_factory(
                "feeder_installed", "feeder_installed",
                BinarySensorDeviceClass.PLUG, EntityCategory.DIAGNOSTIC,
            )(coordinator),
            _bool_sensor_factory(
                "feeder_front_blocked", "feeder_front_sensor",
                BinarySensorDeviceClass.OCCUPANCY,
            )(coordinator),
            _bool_sensor_factory(
                "feeder_rear_blocked", "feeder_rear_sensor",
                BinarySensorDeviceClass.OCCUPANCY,
            )(coordinator),
        ])
    if model.has_laser_modules:
        entities.extend([
            _bool_sensor_factory(
                "diode_laser_installed", "diode_laser_installed",
                BinarySensorDeviceClass.PLUG, EntityCategory.DIAGNOSTIC,
            )(coordinator),
            _bool_sensor_factory(
                "inkjet_module_installed", "inkjet_module_installed",
                BinarySensorDeviceClass.PLUG, EntityCategory.DIAGNOSTIC,
            )(coordinator),
        ])
    # ``air_assist_connected`` migrated to the AirPump / AirPumpV2
    # accessory child device (see ``protocols/accessories/air_pump``).
    # The laser-state ``state.air_assist_enabled`` is merged into the
    # accessory's ``fields["connected"]`` by ``_poll_accessories``.

    if model.has_cooling_fan:
        entities.append(
            _bool_sensor_factory(
                "cooling_fan_running", "cooling_fan_running",
                BinarySensorDeviceClass.RUNNING,
            )(coordinator)
        )
    if model.has_smoking_fan_install_state:
        # The firmware reports whether the exhaust fan is installed,
        # never whether it runs; the Exhaust fan switch shows that.
        entities.append(_WSV2ExhaustFanInstallSensor(coordinator))
        _remove_retired_entity(
            coordinator, "binary_sensor", "smoking_fan_running",
        )
    elif model.has_smoking_fan:
        entities.append(
            _bool_sensor_factory(
                "smoking_fan_running", "smoking_fan_running",
                BinarySensorDeviceClass.RUNNING,
            )(coordinator)
        )
    if model.has_inkjet_sensors:
        entities.extend([
            _bool_sensor_factory(
                "film_buffer_ready", "film_buffer_ready",
            )(coordinator),
            _bool_sensor_factory(
                "film_position_ready", "film_position_ready",
            )(coordinator),
            _bool_sensor_factory(
                "heater_connected", "heater_connected",
                BinarySensorDeviceClass.CONNECTIVITY,
            )(coordinator),
        ])
    if model.has_powder_loop:
        entities.append(
            _bool_sensor_factory(
                "powder_loop_running", "powder_loop_running",
                BinarySensorDeviceClass.RUNNING,
            )(coordinator)
        )

    if model.has_ink_cartridges:
        # O1 Omni: doors report True = open; waste tank ``level`` 2 =
        # full; the air filter flag is True when installed.
        entities.extend([
            _bool_sensor_factory(
                "front_door_open", "front_door",
                BinarySensorDeviceClass.DOOR,
            )(coordinator),
            _bool_sensor_factory(
                "rear_door_open", "rear_door",
                BinarySensorDeviceClass.DOOR,
            )(coordinator),
            _bool_sensor_factory(
                "waste_tank_full", "waste_tank_full",
                BinarySensorDeviceClass.PROBLEM,
            )(coordinator),
            _bool_sensor_factory(
                "waste_tank_present", "waste_tank_present",
            )(coordinator),
            _bool_sensor_factory(
                "filter_installed", "filter_installed",
                None,
                EntityCategory.DIAGNOSTIC,
            )(coordinator),
        ])

    # Always-on binary sensors (V2 baseline)
    entities.append(
        _bool_sensor_factory(
            "alarm_present", "alarm",
            BinarySensorDeviceClass.PROBLEM,
        )(coordinator)
    )
    # ``beep_enabled`` / ``gap_check_enabled`` / ``machine_lock_check_enabled``
    # diagnostic binary-sensors removed in v2.5.4 — the writable config
    # switches ("Beep", "Cover check", "Stops when moved") already
    # expose this state, the diagnostic mirrors were pure duplication.
    if model.has_uv_fire:
        entities.append(
            _bool_sensor_factory(
                "uv_fire_alarm", "uv_fire_alarm",
                BinarySensorDeviceClass.SMOKE,
            )(coordinator)
        )
    if model.has_water_cooling:
        entities.extend([
            _bool_sensor_factory(
                "water_pump_running", "water_pump_running",
                BinarySensorDeviceClass.RUNNING,
            )(coordinator),
            _bool_sensor_factory(
                "water_line_ok", "water_line_ok",
                BinarySensorDeviceClass.PROBLEM,
            )(coordinator),
        ])
    if model.has_cpu_fan:
        entities.append(
            _bool_sensor_factory(
                "cpu_fan_running", "cpu_fan_running",
                BinarySensorDeviceClass.RUNNING,
            )(coordinator)
        )
    # M2 inkjet head — read-only status from
    # ``/v1/project/inkjet/{cap-status,ink-status,info}``.
    if model.has_inkjet:
        entities.extend([
            _bool_sensor_factory(
                "inkjet_head_capped", "inkjet_head_capped",
                BinarySensorDeviceClass.LOCK,
            )(coordinator),
            _bool_sensor_factory(
                "inkjet_toner_installed", "inkjet_toner_installed",
                BinarySensorDeviceClass.PLUG,
            )(coordinator),
            _bool_sensor_factory(
                "inkjet_calibrated", "inkjet_calibrated",
                None,
                EntityCategory.DIAGNOSTIC,
            )(coordinator),
        ])
    return entities


def build_wsv2_switches(coordinator: XtoolCoordinator) -> list[SwitchEntity]:
    entities: list[SwitchEntity] = []
    model = coordinator.model

    # Config-backed toggles (always available on V2 firmware).
    # ``flameAlarm`` is a plain boolean in Studio's
    # ``handleControlFlame`` setter (``kv:{flameAlarm: t}`` where
    # ``t`` is ``true``/``false``) — the firmware accepts bool
    # writes and the ``_WSV2ConfigSwitch`` ``set_config`` retry
    # logic re-sends as bool if int is rejected. Gated on
    # ``has_flame_alarm`` so non-laser models stay clean.
    # (key, config key, state attribute)
    baseline_switches = [
        ("beep_enable", "beepEnable", "beep_enabled_v2"),
        ("gap_check", "gapCheck", "gap_check_enabled"),
        # ``filter_check`` (config key ``filterCheck``) removed in
        # v2.5.4 — confirmed absent from every xTool Studio bundle
        # and rejected by F2 Ultra UV firmware. Filter-check
        # enforcement is implicit in the Purifier accessory's
        # presence.
        # ``purifier_check`` + ``purifier_continue`` migrated to the
        # Purifier accessory child device; the entity layer surfaces
        # them on the AP2 / AP2-Large / AP2-Max accessory whenever
        # one is currently paired (laser-state values are merged via
        # ``WSV2Coordinator._poll_accessories``).
    ]
    settings = model.protocol_class.SETTINGS
    if not model.is_read_only:
        entities.extend(
            _WSV2ConfigSwitch(coordinator, key, config_key, state_attr)
            for key, config_key, state_attr in baseline_switches
            if settings is None or config_key in settings
        )
    if model.has_print_controls:
        entities.extend([
            _WSV2ConfigSwitch(
                coordinator, "beep_enable", "beepEnable", "beep_enabled_v2",
            ),
            _DT002AirPurifierSwitch(coordinator),
        ])
    if model.has_flame_alarm:
        # Disabled by default in the entity registry — disabling
        # this switch means no flame alarm will be triggered per
        # xTool Studio's own warning ("Fires may cause serious
        # injuries and property damage"). Users who need
        # programmatic control can enable it explicitly.
        entities.append(
            _WSV2FlameAlarmSwitch(
                coordinator, "flame_alarm_v2", "flameAlarm",
                "flame_alarm_v2_enabled",
                enabled_default=False,
            )
        )
    if coordinator.access_control_supported is not False:
        # Studio's "Access control" (bundle label
        # ``enable_access_control``): once enabled, every job needs
        # the check at the machine before it starts (open the
        # enclosure, press the machine's button, close it, then
        # start), and Studio turns off autofocus, framing and offline
        # processing. Wire is the standard ``/v1/device/configs`` PUT
        # with ``{mdMode: bool}``. Only on the units Studio offers it
        # on; while that is not known yet, the switch is made and
        # removes itself once the SKU shows it does not apply.
        entities.append(_WSV2AccessControlSwitch(coordinator))
    if model.has_machine_lock:
        # F2 Ultra UV (and the rest of the F-series V2 firmware) types
        # the Stops-when-moved enforcement field as the ``workingMode``
        # *enum*. Polarity confirmed via Issue #4 v2.5.4 retest:
        # ``"NORMAL"`` = enforcement on (stationary mode),
        # ``"HANDLE"`` = enforcement off (handheld override).
        entities.append(
            _WSV2EnumConfigSwitch(
                coordinator, "stops_when_moved", "workingMode",
                "stops_when_moved",
                on_value="NORMAL", off_value="HANDLE",
            )
        )
    if model.has_drawer:
        entities.append(
            _WSV2ConfigSwitch(
                coordinator, "drawer_check", "drawerCheck", "drawer_check",
            )
        )
    if model.has_trial_run_check:
        # Studio's "Smart trial run check": before a job with the diode,
        # fiber or MOPA module, the X1 checks for anomalies first
        entities.append(
            _WSV2ConfigSwitch(
                coordinator, "trial_run_check", "focusDetectControlEnable", "trial_run_check",
            )
        )
    if model.has_device_sleep:
        entities.append(
            _WSV2ConfigSwitch(
                coordinator, "device_sleep", "autoSleepEnable",
                "auto_sleep_enable",
            )
        )

    # Peripheral-control toggles
    if model.has_cooling_fan:
        entities.append(_WSV2PeripheralSwitch(
            coordinator, "cooling_fan", "cooling_fan", "cooling_fan_running",
            SwitchDeviceClass.SWITCH,
        ))
    if model.has_smoking_fan:
        entities.append(_WSV2PeripheralSwitch(
            coordinator, "smoking_fan", "smoking_fan", "smoking_fan_running",
            SwitchDeviceClass.SWITCH,
        ))

    if model.has_ir_led:
        # Studio's ``controlRedLed`` peripheral defines two indices
        # (``closeup`` + ``global``), but the F1V2 firmware decompile
        # shows no branching on the ``index`` parameter — both
        # values drive the same physical LED on V2 hardware (the
        # ``global_ir.json`` calibration file confirms a single LED
        # array). Keeping just the ``global`` index avoids surfacing
        # a redundant duplicate entity; if a future model genuinely
        # exposes two LEDs the ``closeup`` variant can be added back.
        # User-facing label is "Red dot" (matches Studio's wording);
        # icon is the laser-pointer crosshair Studio uses too.
        # Uses the restoring switch subclass — firmware provides no
        # read for the IR LED state, so the last HA-side write is
        # replayed on restart until the user toggles again.
        entities.append(
            _WSV2IRLedSwitch(
                coordinator, "ir_led", "ir_led",
                "ir_led_global",
                SwitchDeviceClass.SWITCH,
                extra={"index": "global"},
            )
        )
    if model.has_digital_lock:
        entities.append(
            _WSV2PeripheralSwitch(
                coordinator, "digital_lock", "digital_lock", "cover_locked",
                SwitchDeviceClass.SWITCH,
            )
        )
    return entities


def build_wsv2_numbers(coordinator: XtoolCoordinator) -> list[NumberEntity]:
    # ``air_assist_close_delay`` migrated to the AirPump accessory
    # child device. See ``protocols/accessories/air_pump.py``.
    # ``sleep_timeout`` + ``sleep_timeout_open_gap`` removed —
    # firmware-string audit (F1V2 decompile) shows no
    # ``sleepTimeout`` / ``sleepTimeoutOpenGap`` config-key handler
    # on V2 hardware. Studio displays them but the device no-ops
    # the writes, so the entities surfaced Unknown forever.
    entities: list[NumberEntity] = [
        # Studio writes both ``purifierTimeout`` *and* ``EXTPurifierTimeout``
        # for the "Exhaust time after processing" slider. ha-xtool used to
        # send ``smokingFanDelay`` which the device rejects with
        # ``code 1: failed`` on F2 family V2 firmware (Issue #4 v2.5.4
        # retest). Switching to ``purifierTimeout`` matches Studio. The
        # accompanying ``EXTPurifierTimeout`` is sibling-only and the
        # main entity already syncs it via the device-config push.
        _WSV2ConfigNumber(
            coordinator, "smoking_fan_duration", "purifierTimeout",
            "smoking_fan_duration", 1, 600, 1,
            UnitOfTime.SECONDS, "mdi:fan-clock",
        ),
        # ``fire_level`` Number removed in v2.5.7 — bundle audit
        # showed ``fireLevel`` is absent from every V2 Studio
        # bundle (GS006/GS009/GS004/GS007/HJ003/DT001/M1Ultra/P2S/P3/
        # GS003/GS005/F1). Pure ha-xtool invention; the firmware
        # never accepted the writes. The S1 family still consumes
        # ``state.fire_level`` from M340 (separate code path).
    ]
    model = coordinator.model
    if model.is_read_only:
        entities = []
    if model.has_print_controls:
        entities.append(_DT002FillLightAutoOff(coordinator))
    if getattr(model, "has_focus_control", False) and not model.is_read_only:
        entities.append(WSV2FocusHeight(coordinator))
    # ``air_assist_gear_cut`` + ``air_assist_gear_engrave`` migrated
    # to the AirPump accessory child device (the per-job-mode default
    # gear is conceptually an AirPump setting even though the wire
    # path is the laser's ``/v1/device/configs`` API).
    # ``fill_light_auto_off`` Number removed in v2.5.4 — confirmed
    # absent from every xTool Studio bundle (search for
    # ``fillLightAutoOff`` returns zero hits) and the V2 device
    # ignores writes. Fill-light brightness goes back to 0 manually
    # if needed; no firmware-managed auto-off exists.
    # ``ir_light_auto_off`` config-number removed — the
    # ``irLightAutoOff`` config key is absent from the F1V2
    # firmware decompile; Studio displays it but the V2 device
    # ignores writes.
    # ``purifier_timeout`` migrated to the Purifier accessory child
    # device. The laser-host config value is merged into the AP2
    # accessory's ``fields["purifier_timeout"]`` via
    # ``WSV2Coordinator._poll_accessories``.
    if model.has_camera_exposure:
        # P-family kept the legacy dual exposure config keys
        # (``exposureOverview`` / ``exposureCloseup``). Single-camera
        # V2 firmware doesn't expose these — the exposure is set via
        # ``POST /v1/camera`` directly with no persistent config key.
        # Build the dual entities only when the model is genuinely
        # dual-camera; the single-camera case stays unbuilt until a
        # firmware sample confirms an alternative wire shape.
        if model.camera_names == ("overview", "closeup"):
            entities.extend([
                _WSV2ConfigNumber(
                    coordinator, "camera_exposure_overview", "exposureOverview",
                    "camera_exposure_overview", 0, 255, 1, None, "mdi:camera-iris",
                ),
                _WSV2ConfigNumber(
                    coordinator, "camera_exposure_closeup", "exposureCloseup",
                    "camera_exposure_closeup", 0, 255, 1, None, "mdi:camera-iris",
                ),
            ])
    if model.has_display_screen:
        entities.append(WSV2DisplayBrightness(coordinator))
    entities.extend(
        _WSV2CameraThumbnailRefresh(coordinator, key, name)
        for key, name in _camera_keys(coordinator)
    )
    if getattr(model, "has_camera_calibration", False) and "main" in model.camera_names:
        entities.extend(
            _WSV2CameraViewNumber(coordinator, *setting)
            for setting in CAMERA_VIEW_SETTINGS
        )
    return entities


def build_wsv2_selects(coordinator: XtoolCoordinator) -> list[SelectEntity]:
    model = coordinator.model
    entities: list[SelectEntity] = [
        _WSV2CameraPerspectiveSelect(coordinator, key, name)
        for key, name in _camera_keys(coordinator)
        if any(spec[0] == name for spec in getattr(model, "camera_perspectives", ()) or ())
    ]
    if model.has_exhaust_fan_speed:
        # Studio's X1 setting: 75 / 90 / 100 % as 750 / 900 / 1000
        entities.append(_WSV2ConfigSelect(
            coordinator, "exhaust_fan_speed", "smokeFanSpeed", "exhaust_fan_speed",
            {"75": 750, "90": 900, "100": 1000}, "mdi:fan",
        ))
    if model.has_flame_sensitivity:
        # Studio's X1 flame alarm setting (FLAME_LEVEL: LOW 1, HIGH 3)
        entities.append(_WSV2ConfigSelect(
            coordinator, "flame_alarm_sensitivity", "flameSensitivity",
            "flame_sensitivity", {"low": 1, "high": 3}, "mdi:fire-alert",
        ))
    # ``WSV2FlameAlarmSelect`` removed in v2.5.4 — firmware types
    # ``flameAlarm`` strictly as boolean, the writable switch already
    # covers it. ``WSV2FlameLevelSelect`` removed in v2.5.4 (firmware
    # rejects ``flameLevelHLSelect``). ``WSV2PurifierSpeedSelect``
    # migrated to the Purifier accessory child device — the entity
    # surfaces only when an AP2 / AP2-Large / AP2-Max is currently
    # paired.
    return entities


def build_wsv2_lights(coordinator: XtoolCoordinator) -> list[LightEntity]:
    model = coordinator.model
    if model.has_print_controls:
        return [_DT002FillLight(coordinator)]
    if model.named_fill_lights:
        return [
            WSV2NamedFillLight(coordinator, name, full, highest)
            for name, full, highest in model.named_fill_lights
        ]
    if model.has_fill_light_dual:
        return [
            WSV2FillLightFront(coordinator),
            WSV2FillLightBack(coordinator),
        ]
    if model.has_fill_light:
        return [WSV2FillLight(coordinator)]
    return []


class WSV2SyncBlade(XtoolEntity, ButtonEntity):
    """Turn the multi-function carriage so it identifies its blade.

    The carriage turns, so the button is only available while it is
    fitted.
    """

    _attr_translation_key = "sync_blade"
    _attr_icon = "mdi:knife"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(coordinator)
        self._set_unique_id("sync_blade")

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            super().available
            and data is not None
            and data.workhead_id == tool_heads.MULTI_FUNCTION_CARRIAGE
        )

    async def async_press(self) -> None:
        await self.coordinator.protocol.sync_blade()
        await self.coordinator.async_request_refresh()


def build_wsv2_buttons(coordinator: XtoolCoordinator) -> list[ButtonEntity]:
    # NOTE: WSV2Reboot and WSV2SyncTime are deliberately omitted —
    # `reboot` and `setTime` are not real keys on /v1/device/configs
    # for any V2 model in the Studio bundle, and the firmware rejects
    # them with `code 1: failed`. The classes are kept in this module
    # for future use if a real wire path is identified.
    entities: list[ButtonEntity] = []
    if not coordinator.model.is_read_only:
        entities.extend([
            WSV2PauseJob(coordinator),
            WSV2ResumeJob(coordinator),
            WSV2CancelJob(coordinator),
        ])
    if coordinator.model.has_print_controls:
        entities.extend(_dt002_job_buttons(coordinator))
        entities.append(_DT002WakeUp(coordinator))
    # XY-home + Move-to-origin only make sense on gantry models. Galvo
    # devices (F2 family, F1 portable …) have no XY motion path and
    # would only see ``code 1: failed`` if the buttons were pressed.
    if coordinator.model.has_laser_head_position:
        entities.append(WSV2HomeXY(coordinator))
        entities.append(WSV2HomeLaser(coordinator))
    if coordinator.model.has_z_axis:
        entities.append(WSV2HomeAll(coordinator))
        entities.append(WSV2HomeZ(coordinator))
    if coordinator.model.has_distance_measure:
        entities.append(WSV2MeasureDistance(coordinator))
    if coordinator.model.has_feeder_control:
        entities.append(WSV2FeederRelease(coordinator))
    if coordinator.model.has_focus_control and not coordinator.model.is_read_only:
        entities.append(WSV2Autofocus(coordinator))
    if coordinator.model.has_platform_accessories:
        entities.append(WSV2ReconnectBluetoothAccessories(coordinator))
    if coordinator.model.has_tool_heads and not coordinator.model.is_read_only:
        entities.append(WSV2SyncBlade(coordinator))
    # Z-axis homing button removed in v2.5.7: HA Core has no entity-
    # level action confirmation, only per-Lovelace-card
    # ``tap_action.confirmation``. The button physically moves the
    # laser head — automation / mis-click can crash it into the
    # workpiece. Users can still trigger it from xTool Studio.
    return entities


def build_wsv2_cameras(coordinator: XtoolCoordinator) -> list[Camera]:
    """Build one camera entity per ``model.camera_names`` entry.

    Each entity serves both ``async_camera_image`` (still
    snapshot, cached) and ``handle_async_mjpeg_stream`` (live
    preview). The earlier split into snapshot + live entities
    surfaced four entries on dual-camera devices; collapsed in
    v2.5.4. Skipping when ``camera_names`` is empty avoids
    creating entities whose wire-shape we haven't audited.
    """
    if not coordinator.model.has_camera:
        return []
    names = coordinator.model.camera_names
    if not names:
        return []

    # When the model exposes a single camera the entity-id key stays
    # generic ("camera") and the translated label is just "Camera".
    # Multi-camera models keep the per-name suffix
    # ("camera_main", "camera_deep") so HA shows them distinctly.
    is_single = len(names) == 1
    cameras: list[Camera] = []
    icons = ("mdi:camera-document", "mdi:cctv")
    for idx, name in enumerate(names):
        suffix = "" if is_single else f"_{name}"
        key = f"camera{suffix}"
        cameras.append(
            _WSV2Camera(
                coordinator, key, name,
                icons[min(idx, len(icons) - 1)],
            )
        )
    if coordinator.model.has_fire_record:
        cameras.append(
            _WSV2Camera(coordinator, "camera_fire_record", "fireRecord",
                        "mdi:fire-alert")
        )
    return cameras


class WSV2CalibrationImage(_CameraDeviceEntity, ImageEntity):
    """The main camera's raw photo with its calibration grid drawn on it.

    Diagnostic: shows the area Studio's camera calibration covers and
    how the lens bends it. Made once after Home Assistant starts, from a
    new photo and the laser's calibration file, when it is first shown.
    Nothing on the laser changes.
    """

    _attr_translation_key = "calibration_image"
    _attr_content_type = "image/jpeg"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        _CameraDeviceEntity.__init__(self, coordinator)
        ImageEntity.__init__(self, coordinator.hass)
        self._set_unique_id("camera_main_calibration_image")
        if not self._use_camera_device("main"):
            self._attr_translation_key = "camera_main_calibration_image"
        self._image: bytes | None = None
        self._attr_image_last_updated = dt_util.utcnow()

    async def async_image(self) -> bytes | None:
        if self._image is not None:
            return self._image
        protocol = self.coordinator.protocol
        raw = await protocol.camera_calibration_file()
        calibration = parse_calibration(raw) if raw else None
        if calibration is None:
            return None
        photo = await protocol.camera_snap("main")
        if not photo:
            return None
        self._image = await self.hass.async_add_executor_job(
            calibration_overlay, photo, calibration,
        )
        return self._image


def build_wsv2_images(coordinator: XtoolCoordinator) -> list[ImageEntity]:
    """The main camera's calibration image, where the laser has one."""
    model = coordinator.model
    if (
        getattr(model, "has_camera_calibration", False)
        and "main" in (getattr(model, "camera_names", ()) or ())
    ):
        return [WSV2CalibrationImage(coordinator)]
    return []


def build_wsv2_updates(coordinator: XtoolCoordinator) -> list[UpdateEntity]:
    if not coordinator.model.firmware_content_id:
        return []
    return [WSV2FirmwareUpdate(coordinator)]


class WSV2FireWarningEvent(XtoolEvent):
    """Flame-detector triggered / cleared (V2: ``state.alarm_present`` edge)."""

    _kind = "fire_warning"
    _attr_icon = "mdi:fire-alert"

    def __init__(self, coordinator: XtoolCoordinator) -> None:
        super().__init__(
            coordinator, "fire_warning", WSV2_FIRE_WARNING_EVENT_TYPES,
        )


def build_wsv2_events(coordinator: XtoolCoordinator) -> list[EventEntity]:
    entities: list[EventEntity] = [
        WSV2JobEvent(coordinator),
        WSV2ErrorEvent(coordinator),
    ]
    if not coordinator.model.has_generic_alarms or coordinator.model.has_fire_alarm_code:
        entities.append(WSV2FireWarningEvent(coordinator))
    if coordinator.model.has_button_event:
        entities.insert(0, WSV2ButtonEvent(coordinator))
    return entities
