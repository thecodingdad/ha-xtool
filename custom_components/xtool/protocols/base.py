"""Shared base classes, dataclasses and parse helpers for xTool protocols."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..const import DEFAULT_DEVICE_NAME

if TYPE_CHECKING:
    from typing import Any  # noqa: F401
    from ..const import XtoolStatus
    from ..coordinator import XtoolCoordinator

_LOGGER = logging.getLogger(__name__)

# Regex used by every M-code-speaking protocol to extract parameters from a
# response, e.g. "M13 A70 B70" -> {"A": "70", "B": "70"}.
_PARAM_RE = re.compile(r"([A-Z])(-?[\d.]+)")


# --- Dataclasses describing devices and their state -------------------------


@dataclass
class LaserInfo:
    """Parsed laser module info (S1 M116 or REST /getlaserpowerinfo)."""

    laser_type: int = 0
    power_watts: int = 0
    laser_producer: int = 0
    process_type: int = 0
    laser_tube: int = 0
    laser_type_name: str = ""  # explicit string from machineInfo (e.g. "CO2")

    @property
    def type_name(self) -> str:
        if self.laser_type_name:
            return self.laser_type_name
        # Lazy import — laser type names live in the S1 module.
        from .s1 import get_laser_type_name

        return get_laser_type_name(self.laser_type, self.power_watts)

    @property
    def description(self) -> str:
        if self.power_watts == 0:
            return "Not detected"
        return f"{self.power_watts}W {self.type_name}"


@dataclass
class DeviceInfo:
    """Static device information shared across protocols."""

    serial_number: str = ""
    device_name: str = ""
    laser: LaserInfo = field(default_factory=LaserInfo)
    main_firmware: str = ""
    laser_firmware: str = ""
    wifi_firmware: str = ""
    mac_address: str = ""
    hardware_version: str = ""
    sku: str = ""  # WS-V2 machineInfo ``sku``, e.g. "P0101000393..."
    machine_style: str = ""  # WS-V2 machineInfo ``machineStyle``
    workspace_x: float = 0.0
    workspace_y: float = 0.0
    workspace_z: float = 0.0

    @property
    def laser_power_watts(self) -> int:
        return self.laser.power_watts


@dataclass
class ConnectionInfo:
    """Result of a successful connection validation."""

    host: str = ""
    name: str = ""
    serial_number: str = ""
    firmware_version: str = ""
    laser_power_watts: int = 0
    device_info: DeviceInfo | None = None
    # "V1" for legacy HTTP REST / WS-mcode / D-series, "V2" when the
    # device's TLS WebSocket on port 28900 answered the probe. Persisted
    # in the config entry so future setups skip the probe.
    protocol_version: str = "V1"
    # Resolved model id (matches ``XtoolDeviceModel.model_id`` of the
    # candidate that won the V1/V2 selection). Persisted to entry data so
    # ``async_setup_entry`` re-resolves the exact entry on every reload.
    model_id: str = ""
    # WS-V2 pairing token the device issued (empty when it needs none).
    pairing_token: str = ""


@dataclass
class AccessoryState:
    """Live state of one BT-paired accessory.

    ``type_id`` matches an ``AccessoryDefinition.type_id`` from
    :mod:`accessories.definitions`; ``sn`` is the per-device serial.
    ``fields`` carries the parsed M-code response (see
    :mod:`accessories.mcodes`) and entity ``value_fn`` lookups read
    from there. ``last_seen`` lets the coordinator decide when a
    formerly-paired accessory has dropped off the dongle without
    being explicitly unbound.
    """

    type_id: str
    sn: str
    fields: dict[str, Any] = field(default_factory=dict)
    last_seen: float = 0.0
    # Reached through the laser's platform 2.0 accessory path (the X1's
    # ``/v1/platform/accessories``): the definition's
    # ``platform_entities``, else its entities without controls.
    via_platform: bool = False
    # Read from the laser's list alone (M2): nothing is passed to it, so
    # it has no controls and no firmware update.
    listed_only: bool = False


@dataclass
class XtoolDeviceModel:
    """Capabilities + protocol class for a specific xTool device model."""

    model_id: str
    name: str
    protocol_class: type["XtoolProtocol"] | None = None
    coordinator_class: type["XtoolCoordinator"] | None = None
    has_flame_alarm: bool = False
    has_air_assist_state: bool = False  # REST: poll /peripheral/airassist for connect state
    has_smoking_fan: bool = False
    # The firmware answers ``/v1/peripheral/param?type=smoking_fan``
    # with whether the exhaust fan is installed (``install`` or
    # ``uninstall``), as Studio's GS009-CLASS-4 bundle reads it. The
    # fan's on/off state is never reported.
    has_smoking_fan_install_state: bool = False
    # machineInfo's ``mac`` is not the laser's Wi-Fi MAC on this
    # firmware, and no reply carries the real one: show no MAC.
    has_wrong_machine_info_mac: bool = False
    has_fill_light: bool = False
    has_fill_light_dual: bool = False  # F-family V2: separate Front + Back channels
    # One fill light kept in the ``fillLightBrightness`` config and lit
    # with ``set_bri`` on the ``fill_light`` peripheral, as Studio's
    # F1 Ultra bundles do; the firmware rejects ``fillLightBrightFront``.
    has_fill_light_bri: bool = False
    # Some V2 firmwares only drive the fill-light LED array above a
    # PWM floor (~20/255) — Studio applies a matching offset transform
    # (bundle helper ``Q7``: ``(device-20)*99/235+1`` on read,
    # ``(pct-1)*235/99+20`` on write) so the user-facing slider stays
    # 0-100 %. Models set this to 20 to opt in; the fill-light entity
    # scales HA brightness accordingly. Defaults to 0 (linear
    # passthrough) for models whose bundle uses ``device/255*100``.
    fill_light_device_min: int = 0
    # Fill lights set one by one by name (``PUT
    # /v1/project/peripheral/fill-light?name=<name>``), as Studio's X1
    # extension does: ``(name, device value at 100 %, highest value
    # Studio sets)``. One light entity each.
    named_fill_lights: tuple[tuple[str, int, int], ...] = ()
    has_device_sleep: bool = False  # ``autoSleepEnable`` config bool
    has_move_stop: bool = False
    has_beeper: bool = False
    has_z_axis: bool = False
    has_drawer: bool = False
    has_cover_sensor: bool = False
    has_camera: bool = False
    # Per-camera labels the V2 firmware accepts as the ``name``
    # query parameter of ``GET /v1/camera/snap``. Each entry yields
    # one camera entity (snap + live MJPEG). When ``has_camera`` is
    # set but this tuple is empty, the build skips camera entities.
    # - GS003 / F1Ultra              → ``("main",)``
    # - GS004 / GS006 / GS007 /
    #   GS009 / HJ003 (F2 family +
    #   MetalFab)                    → ``("main", "deep")``
    # - P2 / P2S / P3                → ``("overview", "closeup")``
    #   (V1 legacy naming carried through to their V2 variant).
    camera_names: tuple[str, ...] = ()
    # The cameras have live video: H.264 on the ``media_stream`` socket
    # after ``/v1/platform/camera/live`` (the X1), one camera at a time.
    has_live_video: bool = False
    # (camera, live name) for ``/v1/platform/camera/live``. When set,
    # only these cameras have live video (the P3: Studio's monitor shows
    # ``far`` and ``upside``, not the close camera).
    live_video_names: tuple[tuple[str, str], ...] = ()
    # (camera, stream) for cameras whose photos Studio takes with
    # ``GET /v1/camera/image`` and ``data:{stream}`` instead of
    # ``/v1/camera/snap`` (the P3's ``near`` and ``upside``).
    camera_photo_streams: tuple[tuple[str, str], ...] = ()
    # Cameras without a photo route of their own: their picture comes
    # from the live video (the P3's ``far``, which Studio only takes
    # through its measuring algorithm).
    camera_stills_from_live: tuple[str, ...] = ()
    # The laser position is read with ``PUT`` and ``{action:"get_coord",
    # waitTime:3000}``, as Studio's P3 does; a GET is refused (code -3).
    laser_position_put: bool = False
    # The laser stores a calibration grid for its ``main`` camera
    # (``global_calib.json``); photos are straightened with it, as
    # Studio does (F2 Ultra UV).
    has_camera_calibration: bool = False
    # Other cameras with a calibration file of their own: ``(camera
    # name, file name, pixels per mm of the straightened image, the
    # calibrated area's width and height in mm)``, as the laser's Studio
    # extension names them (P2: ``global_calib.json`` for the overview
    # camera, ``local_calib.json`` for the close camera).
    camera_calibrations: tuple[
        tuple[str, str, float, tuple[float, float]], ...
    ] = ()
    # Calibrated cameras whose crop centre is measured from the
    # calibrated area's origin (the P2 overview's is the laser's home, so
    # the centre is in the laser's coordinates) instead of its centre.
    camera_crop_from_origin: tuple[str, ...] = ()
    # Cameras that look at the bed at an angle: ``(camera name,
    # perspective coefficients, photo size, result size)``. The eight
    # Pillow perspective coefficients map the result to the photo and
    # were measured on a cutting mat so its grid is straight, square
    # and upright.
    camera_perspectives: tuple[
        tuple[str, tuple[float, ...], tuple[int, int], tuple[int, int]], ...
    ] = ()
    # ``(camera name, degrees)``: the turn (counter-clockwise) that sets
    # such a camera upright, used when its perspective correction is
    # switched off.
    camera_rotations: tuple[tuple[str, float], ...] = ()
    # ``(camera name, quarter turns)``: the quarter turns (counter-clockwise)
    # that always set upright a camera whose sensor lies on its side; the
    # whole photo, turned without a crop.
    camera_quarter_turns: tuple[tuple[str, int], ...] = ()
    has_tilt_sensor: bool = False
    has_moving_sensor: bool = False
    has_limit_switch: bool = False
    has_lid_sensor: bool = False
    has_machine_lock: bool = False
    # Only the Safety key sensor, without the F family's Stops-when-moved
    # switch (the X1 reports the key, but has no ``workingMode``).
    has_safety_key: bool = False
    # Laser X / Y position sensors without the homing and move buttons
    # ``has_laser_head_position`` adds (the X1: Studio homes all axes at
    # once only, Z included).
    has_xy_position: bool = False
    # X1 conveyor feeder: whether it is fitted and whether its front and
    # rear sensors are blocked, as Studio reads them.
    has_feeder: bool = False
    # X1 feeder controls as Studio's feeder panel: Release material and
    # the feeder_clamp action (clamp for a thickness), only while idle.
    has_feeder_control: bool = False
    # X1 "Smart trial run check" (config ``focusDetectControlEnable``)
    has_trial_run_check: bool = False
    # X1 modules: the diode galvo, the laser backpack (fiber, MOPA, UV)
    # and the inkjet module, as Studio detects them.
    has_laser_modules: bool = False
    # Wi-Fi signal sensor on its own (``has_laser_info`` adds it with the
    # F2 Ultra UV's lens and calibration sensors).
    has_wifi_signal: bool = False
    # M2: the ``/v1/platform/wifi/info`` push (``rssiDbm``, ``ssid``,
    # ``channel``, every few seconds); its sensors are off until turned on.
    has_wifi_info: bool = False
    # X1 settings: exhaust fan speed and flame alarm sensitivity selects,
    # with the values Studio's settings offer.
    has_exhaust_fan_speed: bool = False
    has_flame_sensitivity: bool = False
    has_ir_led: bool = False
    has_digital_lock: bool = False
    has_distance_measure: bool = False
    has_camera_exposure: bool = False
    has_fire_record: bool = False
    has_laser_head_position: bool = False
    # Focus height read and moved as Studio's manual focus does
    # (``/v1/laser-head/focus/control``; F2 Ultra UV).
    has_focus_control: bool = False
    has_mode_switch: bool = False
    has_purifier_timeout: bool = False
    has_water_cooling: bool = False  # REST: F1 Ultra fiber-laser water loop
    has_z_temp: bool = False  # REST: M1 Ultra Z-axis NTC temperature
    # M2: the riser with its door and baseplate (``/v1/project/peripheral/pallet``)
    has_riser: bool = False
    # M2: the head's and the enclosure's temperature
    # (``/v1/project/laser-head/get-temp``, ``/v1/project/ntc/temperature``)
    has_head_temperature: bool = False
    has_workhead_id: bool = False  # REST: MetalFab detects mounted welding gun head
    # M1 Ultra: quick-swap module, basic carriage tool and the blade in
    # the multi-function carriage (``workhead_ID`` / ``knife_head``).
    has_tool_heads: bool = False
    has_cpu_fan: bool = False  # REST: M1 Ultra CPU fan
    # The ``link`` of the F0F7 accessory tunnel (``/passthrough``,
    # ``/v1/parts/control``). Studio rewrites it per device: ``linkMotion``
    # on the Apparel Printer, ``linkDongle`` on the Apparel Printer Plus.
    accessory_link: str = "uart485"
    # REST: the CPU temperature (°C) in ``/cnc/status``'s ``CPU_TEMP``
    # (M1; Studio does not read it, the M1 reports it in every reply).
    has_cpu_temp: bool = False
    # REST: the job's progress from ``POST /cnc/data?query=progress``
    # (``{progress}``, percent), Studio's M1 ``queryProcessPercent``.
    has_task_progress: bool = False
    # REST: one camera whose photo is ``GET :8329<path>`` (M1: Studio's
    # ``captureImage``, ``/snap?stream=0``).
    single_camera_snap_path: str = ""
    has_uv_fire: bool = False  # REST: F1U / M1U / P2S UV-based fire sensor
    # WS-V2 F2 Ultra UV: Status shows Focusing, Warming up (UV laser not
    # ready) and Laser overheat, read and pushed as Studio does.
    has_uv_laser_status: bool = False
    # WS-V2 F2 Ultra UV: Engraving lens and Wi-Fi signal sensors, the
    # Calibration sensor (read only) and the flame record, read as
    # Studio reads them.
    has_laser_info: bool = False
    has_gyro: bool = False  # REST: P2 / P2S / F1U / M1U accelerometer
    has_display_screen: bool = False  # REST: F1 Ultra touchscreen brightness
    has_cooling_fan: bool = False  # WS-V2: built-in cooling-fan peripheral
    has_runtime_stats: bool = False  # WS-V2: /v1/device/statistics exposes
    # last_job_time / working_seconds / standby_seconds
    # WS-V2: the statistics also carry the tool runtime and the
    # configs ``printToolType`` (the M1 Ultra's carry neither)
    has_tool_stats: bool = False
    # WS-V2: Last job time only, from the job result push's ``timeUse``
    # (F2 Ultra UV; its statistics carry no time)
    has_job_result_time: bool = False
    # WS-V2: Studio's "Access control" (config key ``mdMode``; MD is
    # the EU Machinery Directive 2006/42/EC). Studio offers it only
    # on the hardware sold for the EU, which it tells apart by the
    # SKU in ``/v1/device/machineInfo`` (``checkSupportMD``): the
    # SKU must start with one of ``access_control_skus``, or the
    # ``machineStyle`` must be one of ``access_control_machine_styles``.
    # With both empty, every unit of the model has it.
    has_md_mode: bool = False
    access_control_skus: tuple[str, ...] = ()
    access_control_machine_styles: tuple[str, ...] = ()
    has_button_event: bool = False  # WS-V2: /button/status push fires
    has_inkjet: bool = False  # M2: inkjet head + /v1/project/inkjet/*
    has_inkjet_sensors: bool = False  # DT001: ink/water bottles, heater, film sensors
    # The DTF powder loop (Studio's ``powder_loop`` peripheral); the
    # Apparel Printer Plus has none.
    has_powder_loop: bool = False
    # DT002 (O1 Omni): per-cartridge ink levels, moisturizing + waste
    # tanks, front/rear doors, air filter, print-head temperatures,
    # print queue and the active-alarm list.
    has_ink_cartridges: bool = False
    has_ambient_sensors: bool = False  # enclosure temperature + humidity
    # Last job time, working / standby time, UV lamp + air purifier runtime
    has_lifetime_counters: bool = False
    # Last job time, working time and standby time from
    # ``/v1/project/process/statistics`` (X1: no tool runtime of its
    # own and no print tool type)
    has_process_statistics: bool = False
    # WS-V2: working time only, from machineInfo's ``worktime`` (F2
    # Ultra UV; its statistics carry no time)
    has_machine_info_worktime: bool = False
    # O1 Omni: Studio's print controls (pause / resume / start / cancel,
    # wake up), the fill light and the printer settings Studio's device
    # panel writes (beep, air purifier, fill-light auto-off).
    has_print_controls: bool = False
    # Hides the shared WS-V2 controls (Beep + Cover-check switches,
    # exhaust post-run Number, Pause / Resume / Cancel buttons) on
    # models whose write surface differs and isn't verified yet.
    is_read_only: bool = False
    # WS-V2 treats any alarm-list entry as a fire-warning edge. Set on
    # models whose alarm list mostly carries door / consumable notices
    # so no ``fire_warning`` event entity is created.
    has_generic_alarms: bool = False
    # BT accessory subsystem. Default True — every Studio bundle (S1
    # / D-series / REST / WS-V2) defines ``getAllDangleConnectList``
    # (M9098), and the firmware returns an empty list when no dongle
    # is attached, so the per-poll cost on accessory-less devices is
    # one no-op M-code per cycle. Models that demonstrably can't
    # tunnel BT (e.g. firmware bundles that confirm no
    # ``/passthrough`` or ``/v1/parts/control`` route) opt out
    # explicitly with ``has_bt_accessories=False``.
    has_bt_accessories: bool = True
    # The laser lists its accessories (Bluetooth and wired) itself and
    # passes M-codes to them by accessory id: ``/v1/platform/accessories``
    # (X1).
    has_platform_accessories: bool = False
    # The laser lists its accessories with each one's last report
    # (``common_status``), and nothing is passed to them (M2).
    has_listed_accessories: bool = False
    # A fire warning from the alarm Studio treats as fire (X1: code 1001),
    # on a model whose other alarms are generic.
    has_fire_alarm_code: bool = False
    firmware_content_id: str = ""
    firmware_multi_package: bool = False
    firmware_board_ids: tuple[str, ...] = ()
    firmware_machine_type: str = ""
    firmware_flash_strategy: str = "default"  # REST family: "default" or "m1_four_step"
    # Protocol version this entry targets. ``"V1"`` for legacy HTTP REST /
    # WS-mcode / D-series, ``"V2"`` for the WS-tunneled API on port 28900.
    # Two registry entries can share the same ``model_id`` as long as they
    # differ in ``protocol_version`` — they represent the same physical
    # device on different firmware lines.
    protocol_version: str = "V1"
    # Substrings to match against the discovered device name. Empty defaults
    # to ``(model_id,)``. Both V1 and V2 siblings of the same device share
    # the same discovery_match so the candidate-list step in
    # ``validate_connection`` returns both.
    discovery_match: tuple[str, ...] = ()


@dataclass
class XtoolDeviceState:
    """Current state of an xTool device, updated by the coordinator."""

    # Connection
    available: bool = False

    # Status — each protocol's poll_state writes the canonical XtoolStatus
    # enum directly; raw → enum mapping lives in the family protocol module.
    status: "XtoolStatus | None" = None
    device_name: str = ""
    serial_number: str = ""
    firmware_version: str = ""
    laser: object = None  # LaserInfo, set by coordinator

    # Fill light
    fill_light_a: int = 0
    fill_light_b: int = 0
    light_active: bool = True

    # Position
    position_x: float = 0.0
    position_y: float = 0.0
    position_z: float = 0.0
    # Material thickness the laser is focused on, in mm, as Studio
    # shows it (laser-head Z minus 6). None until the laser reports it.
    focus_thickness: float | None = None

    # Settings
    # ``flame_alarm`` carries the legacy 3-state sensitivity int
    # used by S1 (M340) / REST V1 / D-series — those firmwares
    # genuinely expose sensitivity levels. V2 firmware (F-family,
    # P-family, MetalFab) types ``flameAlarm`` strictly as boolean
    # and is served by the ``flame_alarm_v2`` switch instead.
    flame_alarm: int = 0
    fire_level: int = 0
    beeper_enabled: bool = False
    move_stop_enabled: bool = False
    smoking_fan_on: bool = False
    smoking_fan_duration: int = 120
    air_assist_close_delay: int = 10
    air_assist_enabled: bool = False
    air_assist_level: int = 0
    air_assist_connected: bool | None = None  # REST: /peripheral/airassist state
    air_assist_gear_cut: int = 0  # REST: airassistCut config (default cut gear)
    air_assist_gear_grave: int = 0  # REST: airassistGrave config (default engrave gear)

    # REST diagnostic / config — last_button_event reused from WS-V2
    sleep_timeout: int | None = None  # /getsleeptimeout (seconds)
    sleep_timeout_open_gap: int | None = None  # /getsleeptimeoutopengap
    fill_light_auto_off: int | None = None  # /getFilllightAutoClosetimout
    ir_light_auto_off: int | None = None  # /getIrlightAutoClosetimout
    beep_enabled: bool | None = None  # /getBeepEnable
    drawer_check: bool | None = None  # /getdrawercheck
    filter_check: bool | None = None  # /getfiltercheck
    purifier_check: bool | None = None  # /getpurifiercheck
    purifier_continue: bool | None = None  # /getpurifiercontinue
    print_tool_type: str = ""  # /getprintToolType
    hardware_type: str = ""  # /gethardwaretype
    # DT001 inkjet-specific
    cpu_temp: int | None = None
    engraving_lens: str | None = None  # WS-V2: none / small / big
    wifi_signal: int | None = None  # WS-V2: dBm
    wifi_ssid: str | None = None
    wifi_channel: int | None = None
    # How Home Assistant reaches the laser ("ethernet" or "wifi"), from
    # the laser's own interface report; None while unknown
    connection: str | None = None
    flame_alarm_record: bool | None = None  # WS-V2: a fire photo is stored
    ambient_temp: float | None = None
    ambient_humidity: float | None = None
    heating_status: int | None = None
    film_buffer_ready: bool | None = None
    film_position_ready: bool | None = None
    powder_loop_running: bool | None = None
    ink_cyan: str | None = None
    ink_black: str | None = None
    ink_magenta: str | None = None
    ink_white: str | None = None
    ink_yellow: str | None = None
    clean_water: str | None = None
    waste_water: str | None = None
    heater_connected: bool | None = None
    water_temperature: float | None = None  # F1 Ultra
    water_flow: float | None = None  # F1 Ultra
    z_temperature: float | None = None  # M1 Ultra
    laser_head_temperature: float | None = None  # M2
    enclosure_temperature: float | None = None  # M2 (``topTemp``)
    workhead_id: str = ""  # mounted tool head (MetalFab raw ID, M1 Ultra tool_heads option)
    basic_carriage: str | None = None  # M1 Ultra basic carriage tool
    blade: str | None = None  # M1 Ultra blade in the multi-function carriage
    workhead_z_height: float | None = None  # M1 Ultra
    flame_level_hl: int | None = None  # config kv flameLevelHLSelect (1=high, 2=low)
    md_mode_enabled: bool | None = None  # config kv mdMode (Studio: "Access control")
    # Push peripheral states
    drawer_open: bool | None = None  # /peripheral/drawer
    riser_connected: bool | None = None  # M2
    riser_door_open: bool | None = None  # M2; None without a riser
    riser_baseplate: bool | None = None  # M2: in place; None without a riser
    cooling_fan_running: bool | None = None  # /peripheral/cooling_fan
    smoking_fan_running: bool | None = None  # /peripheral/smoking_fan (REST)
    smoking_fan_installed: bool | None = None  # V2 smoking_fan install state
    cpu_fan_running: bool | None = None  # /peripheral/cpu_fan (M1U)
    uv_fire_alarm: bool | None = None  # /peripheral/uv_fire_sensor
    water_pump_running: bool | None = None  # /peripheral/water_pump (F1U)
    water_line_ok: bool | None = None  # /peripheral/water_line (F1U)
    gyro_x: float | None = None
    gyro_y: float | None = None
    gyro_z: float | None = None
    # D-series
    redcross_mode: int | None = None  # M97 S0=cross, S1=lowlight
    work_area_left: int = 0
    work_area_right: int = 0
    work_area_up: int = 0
    work_area_down: int = 0
    display_brightness: int | None = None  # F1 Ultra digital_screen
    # Bluetooth dongle accessories (S1)
    ble_accessories: list[dict] | None = None

    # Task
    task_id: str = ""
    task_time: int = 0
    # 0.0–100.0 percent. Only populated by families whose progress
    # endpoint actually returns a percent value (currently D-series
    # ``/progress.progress``); other families leave it at ``None``
    # so the sensor stays unavailable.
    task_progress: float | None = None

    # Lifetime statistics (S1 M2008)
    working_seconds: int | None = None
    session_count: int | None = None
    standby_seconds: int | None = None
    tool_runtime_seconds: int | None = None

    # Diagnostics
    sd_card_present: bool = False
    connection_count: int = 0
    accessories_raw: list[str] = field(default_factory=list)
    riser_base: int = 0

    # BT accessory subsystem — populated by ``coordinator._poll_accessories``
    # for every model with ``has_bt_accessories=True``. Keyed by
    # ``"<type_id>:<sn>"`` (sn falls back to the dongle slot index when the
    # accessory doesn't report one). Each entry carries the decoded
    # M-code fields per :func:`accessories.mcodes.parse_*` plus the
    # accessory-type metadata from :class:`AccessoryDefinition`.
    connected_accessories: dict[str, "AccessoryState"] = field(default_factory=dict)

    # D-series safety
    tilt_stop_enabled: bool = False
    moving_stop_enabled: bool = False
    limit_stop_enabled: bool = False
    tilt_threshold: int = 0
    moving_threshold: int = 0
    flame_alarm_mode: int = 0
    origin_offset_x: float = 0.0
    origin_offset_y: float = 0.0

    # Cover/lid (F1 V2 push events + REST /peripheral/gap)
    cover_open: bool | None = None
    cover_locked: bool | None = None

    # M2 inkjet head — populated by ``M2WSV2Protocol.poll_state`` on
    # models with ``has_inkjet=True``. Read-only surface pulled from
    # ``/v1/project/inkjet/{ink-volume,cap-status,ink-status,info}``.
    # Ink-volume value range is raw numeric until a live device
    # confirms the unit (0-100 percent likely, but bundle lacks an
    # explicit ceiling).
    inkjet_ink_c: int | None = None
    inkjet_ink_m: int | None = None
    inkjet_ink_y: int | None = None
    inkjet_ink_k: int | None = None
    inkjet_head_capped: bool | None = None
    inkjet_toner_installed: bool | None = None
    inkjet_sn: str = ""
    inkjet_version: str = ""
    inkjet_toner_sn: str = ""
    # Cutting plotters (C1): material loaded, and the tool in each slot
    # (Studio's type names, e.g. ``inkjet``, ``fine_cut_knife``)
    material_loaded: bool | None = None
    tool_slot_a: str | None = None
    tool_slot_b: str | None = None
    # The C1's error code while it is in its ``error`` mode, else ``none``
    error_code: str | None = None
    inkjet_calibrated: bool | None = None
    machine_lock: bool | None = None

    # X1 (JS001) — populated by ``X1WSV2Protocol``. Fill lights in the
    # laser's own values (left / right 0-100, near 0-1000).
    fill_light_left: int | None = None
    fill_light_right: int | None = None
    fill_light_near: int | None = None
    feeder_installed: bool | None = None
    feeder_front_blocked: bool | None = None
    feeder_rear_blocked: bool | None = None
    diode_laser_installed: bool | None = None
    # ``none``, ``fiber_30w``, ``mopa_60w``, ``uv_5w`` or ``uv_mopa``
    laser_backpack: str | None = None
    inkjet_module_installed: bool | None = None
    # Paired Bluetooth accessories the laser's Bluetooth module does not
    # reach (X1: its dongle's ``M9098``)
    bluetooth_accessories_disconnected: int | None = None
    exhaust_fan_speed: int | None = None  # 750, 900 or 1000 (per mille)
    flame_sensitivity: int | None = None  # 1 = low, 3 = high
    trial_run_check: bool | None = None

    # DT002 (O1 Omni) — populated by ``DT002WSV2Protocol``. Cartridge
    # dicts are keyed "<ink path>_<slot>" (1-based) and carry
    # ``name, exist, remain_ml, full_ml, percent, low, serial``;
    # moisturizing tanks are keyed "<index>" with the same fields.
    ink_cartridges: dict[str, dict[str, Any]] = field(default_factory=dict)
    moisturizing_tanks: dict[str, dict[str, Any]] = field(default_factory=dict)
    waste_tank_present: bool | None = None
    waste_tank_full: bool | None = None
    front_door_open: bool | None = None
    rear_door_open: bool | None = None
    filter_installed: bool | None = None
    print_head_temperatures: dict[int, float] = field(default_factory=dict)
    active_alarms: list[dict[str, Any]] = field(default_factory=list)
    job_name: str | None = None
    job_progress: float | None = None
    job_time_remaining: int | None = None
    queued_jobs: int | None = None
    air_purifier_runtime_seconds: int | None = None
    uv_lamp_runtime_seconds: int | None = None
    fill_light_on: bool | None = None
    # 0 = the fill light stays on
    fill_light_auto_off_seconds: int | None = None
    air_purifier_on: bool | None = None
    # Which of Studio's print-page buttons it shows now
    can_pause_job: bool = False
    can_resume_job: bool = False
    can_start_job: bool = False
    can_cancel_job: bool = False

    # REST IR LEDs
    ir_led_close: bool = False
    ir_led_global: bool = False

    # P2: each fill light's brightness by index (0-255), and the
    # /config/get settings by Studio's key
    fill_light_levels: dict[int, int] = field(default_factory=dict)
    device_config: dict[str, Any] = field(default_factory=dict)

    # REST camera exposure
    camera_exposure_overview: int = 0
    camera_exposure_closeup: int = 0

    # REST distance measurement
    last_distance_mm: float | None = None
    # P2: the material thickness from the last IR reading, and where it was read
    measured_thickness_mm: float | None = None
    measured_at: tuple[float, float] | None = None

    # AP2 air cleaner
    purifier_speed: int = 0
    purifier_on: bool = False
    purifier_sensor_d: int | None = None
    purifier_sensor_s: int | None = None
    filter_pre: int | None = None
    filter_medium: int | None = None
    filter_carbon: int | None = None
    filter_dense_carbon: int | None = None
    filter_hepa: int | None = None
    purifier_alarm: bool = False
    alarm_present: bool = False

    # F1 V2 push config + diagnostics
    # None until the device has reported them, so their switches show
    # unknown instead of a made-up "off" (or "on") at startup
    flame_alarm_v2_enabled: bool | None = None
    beep_enabled_v2: bool | None = None
    gap_check_enabled: bool | None = None
    machine_lock_check_enabled: bool = False  # legacy — kept for state-restore compatibility
    stops_when_moved: bool | None = None  # mirrors workingMode enum: NORMAL=True, HANDLE=False
    auto_sleep_enable: bool | None = None  # mirrors autoSleepEnable config bool
    purifier_timeout: int = 0
    working_mode: str = ""
    last_button_event: str = ""
    last_job_time_seconds: int = 0


# --- Generic M-code parse helpers (used by S1 + D-series) --------------------


def parse_params(response: str) -> dict[str, str]:
    """Parse parameter values from a response: "M13 A70 B70" -> {A:70, B:70}."""
    return dict(_PARAM_RE.findall(response))


def parse_param_int(response: str, key: str, default: int = 0) -> int:
    params = parse_params(response)
    try:
        return int(params.get(key, str(default)))
    except (ValueError, TypeError):
        return default


def parse_param_float(response: str, key: str, default: float = 0.0) -> float:
    params = parse_params(response)
    try:
        return float(params.get(key, str(default)))
    except (ValueError, TypeError):
        return default


def parse_quoted_string(response: str) -> str | None:
    """Extract the first quoted substring: 'M100 "xTool S1"' -> 'xTool S1'."""
    match = re.search(r'"([^"]*)"', response)
    return match.group(1) if match else None


# --- Firmware update contract ----------------------------------------------


@dataclass
class FirmwareFile:
    """A single firmware file to download and flash."""

    board_id: str
    name: str
    url: str
    md5: str
    file_size: int
    burn_type: str = ""


@dataclass
class FirmwareUpdateInfo:
    """Information about an available firmware update."""

    latest_version: str
    release_summary: str
    files: list[FirmwareFile] = field(default_factory=list)
    total_size: int = 0
    board_versions: dict[str, str] = field(default_factory=dict)


# --- Abstract protocol base --------------------------------------------------


class PairingRequired(ConnectionError):
    """The device wants a button press before it accepts this client."""


class PairingFailed(ConnectionError):
    """Pairing ended without a token: ``reason`` is ``timeout`` or ``blocked``."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"pairing failed: {reason}")
        self.reason = reason


class XtoolProtocol(ABC):
    """Abstract base class for xTool device communication protocols."""

    # Pairs with a button press on the device: has ``pairing_token``,
    # ``on_pairing_token`` and ``pair(timeout)``, and raises
    # PairingRequired / PairingFailed.
    PAIRING = False

    def __init__(self, host: str) -> None:
        self.host = host

    @property
    @abstractmethod
    def connected(self) -> bool:
        ...

    @abstractmethod
    async def connect(self) -> None:
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        ...

    @abstractmethod
    async def get_version(self) -> str | None:
        ...

    @abstractmethod
    async def get_device_info(self) -> DeviceInfo:
        ...

    async def validate(self) -> ConnectionInfo | None:
        try:
            await self.connect()
            info = await self.get_device_info()
            version = await self.get_version()
            firmware = info.main_firmware or version or ""
            return ConnectionInfo(
                host=self.host,
                name=info.device_name or DEFAULT_DEVICE_NAME,
                serial_number=info.serial_number,
                firmware_version=firmware,
                laser_power_watts=info.laser_power_watts,
                device_info=info,
            )
        except Exception as err:
            _LOGGER.debug("Validation failed for %s: %s", self.host, err)
            return None
        finally:
            await self.disconnect()

    # --- Firmware update API --------------------------------------------
    # Default implementations cover protocols without firmware-update
    # support (F1 V2 listener, generic fallback). Each protocol that
    # supports flashing overrides flash_firmware().

    async def get_firmware_versions(self, coordinator) -> dict[str, str]:
        """Per-board current firmware versions for the cloud-update check.

        Multi-package protocols (S1) return a board_id → version dict;
        single-package protocols return ``{"main": <version>}``. ``coordinator``
        provides access to cached values populated during get_device_info.
        """
        return {"main": coordinator.firmware_version} if coordinator.firmware_version else {}

    async def flash_firmware(
        self,
        files: list["FirmwareFile"],
        blobs: list[bytes],
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Flash one or more firmware files to the device.

        Each protocol decides how to consume the list:

        - S1 iterates the boards sequentially (each entry → one ``/burn`` POST).
        - D-series receives a single-element list and POSTs the blob to ``/upgrade``.
        - REST family default treats it as single-blob; the M1 four-step
          strategy expects two entries (script + package) in that order.

        Default raises NotImplementedError so devices that do not implement
        flashing fail fast when the user attempts to install.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement firmware flashing"
        )

    async def upload_accessory_firmware(
        self,
        accessory_type_id: str,
        blob: bytes,
        md5: str,
        filename: str,
        progress_cb: Callable[[float], None] | None = None,
    ) -> None:
        """Upload + trigger a firmware flash on a BT / wired accessory.

        Studio's three-stage flow (mirrored verbatim for S1 / REST V1 /
        D-series — these families serve the same `/parts` + `/v1/parts/firmware`
        endpoints on the laser's main HTTP port 8080):

        1. ``POST /parts`` (multipart, ``filetype=4&filename=<md5>.<ext>&md5=<md5>``)
        2. wait ~5 s, then ``POST /v1/parts/firmware/upgrade`` with
           ``{filename:"<md5>.<ext>"}``
        3. poll ``GET /v1/parts/firmware/upgrade-progress`` until done

        WS-V2 firmware uses a different shape: the blob rides the
        ``file_stream`` channel with ``fileType:2`` and the trigger goes
        through ``parts_control`` against ``/v1/platform/accessories/upgrade``.

        Default raises NotImplementedError so the update entity can
        surface a useful error if a family is missing the implementation.

        ``accessory_type_id`` is the symbolic id ("DuctFan", "Purifier",
        …); each protocol maps it to the numeric Te value when needed.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement accessory firmware upload"
        )
