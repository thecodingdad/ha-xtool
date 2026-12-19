"""Model registry entries for the WS-V2 family.

Each V1 model that has a V2 firmware sibling gets its own V2 entry here.
``model_id`` matches the V1 sibling so device-name discovery stays
consistent; ``protocol_version="V2"`` disambiguates the two registry
rows. Capability flags mirror the V1 sibling for caps that map 1:1
to the V2 entity set; V1-only caps (`has_ir_led`, `has_distance_measure`,
camera-exposure, etc.) get reset because the V2 endpoint mapping has
not yet been verified.

Future V2-only models (devices that ship without a V1 firmware line)
add a single entry here with ``protocol_version="V2"`` — no V1 stub
sibling needed; the candidate-list step in ``validate_connection``
returns the V2 entry directly.
"""

from __future__ import annotations

from ..base import XtoolDeviceModel

from .coordinator import WSV2Coordinator
from .protocol import WSV2Protocol
from .protocol_dt001 import DT001WSV2Protocol
from .protocol_dt002 import DT002WSV2Protocol
from .protocol_m2 import M2WSV2Protocol
from .protocol_p2s import P2SWSV2Protocol
from .protocol_x1 import X1WSV2Protocol


XTOOL_F1_WSV2 = XtoolDeviceModel(
    model_id="F1",
    name="xTool F1",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_cover_sensor=True,
    # F1 (basic / portable galvo): no camera, no fill-light, no gantry.
    firmware_content_id="xTool-f1-firmware",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("F1",),
)


XTOOL_F1_ULTRA_WSV2 = XtoolDeviceModel(
    model_id="F1Ultra",
    name="xTool F1 Ultra",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    # GS002 firmware 40.52.x rejects smoking_fan, cooling_fan,
    # uv_fire_sensor, laser_head, digital_screen, cover, ir_led,
    # drawer, and button with code -3 "error action type !".
    # Only gap, machine_lock, gyro, fill_light, and ext_purifier work.
    has_machine_lock=True,
    has_mode_switch=True,
    has_gyro=True,
    has_camera=True,
    camera_names=("main",),  # Studio F1Ultra V2 bundle → /v1/camera/snap?name=main
    has_camera_exposure=True,
    has_fill_light=True,
    fill_light_device_min=20,  # Studio F1Ultra bundle Q7 transform
    has_fill_light_bri=True,
    has_fire_record=True,
    has_cover_sensor=True,  # gap peripheral works → cover entity
    # Statistics endpoint returns session counts only (no time-based
    # stats like timeModeWorking / timeSystemWork / toolRuntime).
    # has_runtime_stats would gate 5 sensors that always show unknown.
    # No water cooling — fiber + diode galvo, internal/passive cooling.
    firmware_content_id="xTool-f1-ultra-firmware-1.5",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("F1Ultra",),
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on these SKUs (EU units)
    access_control_skus=("P0101000604", "P0101000599",),
)


# F1 Ultra V2 (GS003) — Class-1 safe variant. The "V2" in the name is
# xTool's product label, not the protocol version. This entry covers
# the V2-firmware sibling of GS003.
XTOOL_F1_ULTRA_V2_WSV2 = XtoolDeviceModel(
    model_id="GS003",
    name="xTool F1 Ultra V2",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_uv_fire=True,
    has_gyro=True,
    has_display_screen=True,
    has_camera=True,
    camera_names=("main",),  # Studio GS003 bundle → /v1/camera/snap?name=main
    has_camera_exposure=True,
    has_fill_light=True,
    fill_light_device_min=20,  # Studio GS003 bundle Q7 transform
    has_fill_light_bri=True,
    has_fire_record=True,
    has_laser_head_position=True,
    has_cover_sensor=True,
    has_ir_led=True,
    # No water cooling — fiber + diode galvo, internal/passive cooling.
    firmware_content_id="xTool-f1-ultra-class1-firmware-1.5",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("GS003",),
)


XTOOL_F1_LITE_WSV2 = XtoolDeviceModel(
    model_id="GS005",
    name="xTool F1 Lite",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_button_event=True,  # GS005 bundle defines /button/status push handler
    firmware_content_id="xTool-f1-lite-firmware",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("GS005",),
)


XTOOL_F2_WSV2 = XtoolDeviceModel(
    model_id="F2",
    name="xTool F2",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_camera_exposure=True,
    has_fill_light=True,
    has_fill_light_dual=True,  # GS006 bundle ships front + back channels
    # GS006 uses linear fill-light transform (O7 = device/255*100),
    # not the Q7 offset — keep ``fill_light_device_min`` at 0.
    has_device_sleep=True,  # autoSleepEnable in DEVICE_CONFIG push
    firmware_content_id="xTool-f2-firmware",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("F2",),
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on these SKUs (EU units)
    access_control_skus=("P0101000600", "P0101000601",),
)


XTOOL_F2_ULTRA_WSV2 = XtoolDeviceModel(
    model_id="F2Ultra",
    name="xTool F2 Ultra",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_camera=True,
    camera_names=("main", "deep"),  # GS007 cameraMediaManager exposes main + deep
    has_camera_exposure=True,
    has_fill_light=True,
    has_fill_light_dual=True,  # GS004-CLASS-4 ships front + back channels
    fill_light_device_min=20,  # Studio GS004-CLASS-4 bundle Q7 transform
    has_device_sleep=True,  # autoSleepEnable in DEVICE_CONFIG push
    has_button_event=True,  # GS004-CLASS-4 bundle defines /button/status push
    firmware_content_id="xTool-f2-ultra-firmware",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("F2Ultra",),
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on these SKUs (EU units)
    access_control_skus=("P0101000661", "P0101000659",),
)


XTOOL_F2_ULTRA_SINGLE_WSV2 = XtoolDeviceModel(
    model_id="F2UltraSingle",
    name="xTool F2 Ultra (Single)",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_camera=True,
    camera_names=("main", "deep"),  # GS009 cameraMediaManager exposes main + deep
    has_camera_exposure=True,
    has_fill_light=True,
    has_fill_light_dual=True,  # GS007-CLASS-4 ships front + back channels
    fill_light_device_min=20,  # Studio GS007-CLASS-4 bundle Q7 transform
    has_device_sleep=True,  # autoSleepEnable in DEVICE_CONFIG push
    has_button_event=True,  # GS007-CLASS-4 bundle defines /button/status push
    firmware_content_id="xTool-f2-ultra-single-firmware",
    firmware_machine_type="MXF",
    protocol_version="V2",
    discovery_match=("F2UltraSingle",),
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on these SKUs (EU units)
    access_control_skus=("P0101000665", "P0101000664",),
)


# Upright only (perspective correction off): upside down and about
# 28.5 degrees off the work-surface axes.
F2_ULTRA_UV_DEEP_ROTATION = ("deep", 151.5)

F2_ULTRA_UV_DEEP_PERSPECTIVE = (
    "deep",
    (-2.48556, -1.1963, 3669.39, 1.2289, -2.13509, 1629.09, -4.62593e-05, 8.62153e-05),
    (4000, 3000),
    (1000, 750),
)

XTOOL_F2_ULTRA_UV_WSV2 = XtoolDeviceModel(
    model_id="F2UltraUV",
    name="xTool F2 Ultra UV",
    has_job_result_time=True,
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_smoking_fan_install_state=True,  # Studio GS009-CLASS-4 addonStatus
    has_machine_info_worktime=True,  # machineInfo worktime, as Studio shows
    has_wrong_machine_info_mac=True,  # machineInfo mac is not the Wi-Fi MAC
    has_machine_lock=True,
    has_mode_switch=True,
    has_focus_control=True,  # Studio's manual focus (focus/control goTo)
    has_camera=True,
    camera_names=("main", "deep"),  # GS006 cameraMediaManager exposes main + deep
    has_camera_calibration=True,  # global_calib.json, as Studio
    # The deep camera sits upside down, about 28.5 degrees off the
    # work-surface axes, and looks at the bed at an angle. This maps a
    # 1000 x 750 result onto its 4000 x 3000 photo (measured from the
    # grid lines of a cutting mat).
    camera_perspectives=(F2_ULTRA_UV_DEEP_PERSPECTIVE,),
    camera_rotations=(F2_ULTRA_UV_DEEP_ROTATION,),
    has_camera_exposure=True,
    has_fill_light=True,
    has_fill_light_dual=True,  # GS009-CLASS-4 ships front + back channels
    fill_light_device_min=20,  # Studio GS009-CLASS-4 bundle Q7 transform
    has_device_sleep=True,  # autoSleepEnable in DEVICE_CONFIG push (live capture)
    has_ir_led=True,  # F2UV bundle queries `/v1/peripheral/param?type=ir_led`
    has_button_event=True,  # GS009-CLASS-4 bundle defines /button/status push handler
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on these SKUs (EU units)
    access_control_skus=("P0101000396", "P0101000397",),
    # Air-pump V2 + UV fire sensor are BT-paired accessories on F2UV
    # (`airassistV2` = AirPumpV2, `uv_sensor_wb031` = UvSensor) routed
    # via `/v1/parts/control` — not built-in peripherals; entities
    # would stay Unknown if the flags were set.
    firmware_content_id="xTool-f2-ultra-uv-firmware",
    firmware_machine_type="MXF",
    has_uv_laser_status=True,
    has_laser_info=True,
    protocol_version="V2",
    discovery_match=("F2UltraUV",),
)


# F2 Ultra UV Class 1 — same wire surface as the GS009-CLASS-4 model
# above. The only practical difference is the laser power class
# (Class 1 vs Class 4 per IEC 60825), reflected on the firmware
# side by a separate content_id `xTool-f2-ultra-uv-class1-firmware`
# (added in Studio v1.7.23). Discovery match uses the longer
# "F2UltraUVClass1" suffix so a device that reports it ranks ahead
# of the bare "F2UltraUV" entry; devices that only emit "F2UltraUV"
# (existing Class 4) continue to match the entry above.
XTOOL_F2_ULTRA_UV_CLASS1_WSV2 = XtoolDeviceModel(
    model_id="F2UltraUVClass1",
    name="xTool F2 Ultra UV (Class 1)",
    has_job_result_time=True,
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_smoking_fan_install_state=True,  # Studio GS009-CLASS-4 addonStatus
    has_machine_info_worktime=True,  # machineInfo worktime, as Studio shows
    has_wrong_machine_info_mac=True,  # machineInfo mac is not the Wi-Fi MAC
    has_machine_lock=True,
    has_mode_switch=True,
    has_focus_control=True,  # Studio's manual focus (focus/control goTo)
    has_camera=True,
    camera_names=("main", "deep"),
    has_camera_calibration=True,  # global_calib.json, as Studio
    # The deep camera sits upside down, about 28.5 degrees off the
    # work-surface axes, and looks at the bed at an angle. This maps a
    # 1000 x 750 result onto its 4000 x 3000 photo (measured from the
    # grid lines of a cutting mat).
    camera_perspectives=(F2_ULTRA_UV_DEEP_PERSPECTIVE,),
    camera_rotations=(F2_ULTRA_UV_DEEP_ROTATION,),
    has_camera_exposure=True,
    has_fill_light=True,
    has_fill_light_dual=True,
    fill_light_device_min=20,  # Studio GS009-CLASS-1 bundle Q7 transform
    has_device_sleep=True,
    has_ir_led=True,
    has_button_event=True,
    has_md_mode=True,
    firmware_content_id="xTool-f2-ultra-uv-class1-firmware",
    firmware_machine_type="MXF",
    has_uv_laser_status=True,
    has_laser_info=True,
    protocol_version="V2",
    discovery_match=("F2UltraUVClass1",),
)


XTOOL_M1_WSV2 = XtoolDeviceModel(
    model_id="M1",
    name="xTool M1",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_fill_light=True,
    has_mode_switch=True,
    firmware_content_id="xTool-m1-firmware",
    protocol_version="V2",
    discovery_match=("M1",),
)


XTOOL_M1_ULTRA_WSV2 = XtoolDeviceModel(
    model_id="M1Ultra",
    name="xTool M1 Ultra",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_gyro=True,
    has_cpu_fan=True,
    has_fill_light=True,
    has_uv_fire=True,
    has_tool_heads=True,
    has_z_temp=True,
    has_machine_lock=True,   # M1Ultra bundle exposes workingMode HANDLE/NORMAL
    has_runtime_stats=True,  # standbyTime; no tool runtime or printToolType (40.41.018)
    has_button_event=True,   # M1Ultra bundle defines LONG_PRESS push handler
    firmware_content_id="xTool-m1-ultra-firmware",
    firmware_machine_type="MLM",
    protocol_version="V2",
    discovery_match=("M1Ultra",),
)


XTOOL_P2_WSV2 = XtoolDeviceModel(
    model_id="P2",
    name="xTool P2",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_camera=True,
    camera_names=("overview", "closeup"),
    has_camera_exposure=True,
    has_digital_lock=True,
    has_distance_measure=True,
    has_laser_head_position=True,
    has_mode_switch=True,
    has_fill_light=True,
    has_ir_led=True,
    has_gyro=True,
    has_water_cooling=True,
    firmware_content_id="xTool-p2-firmware",
    firmware_machine_type="MXP",
    protocol_version="V2",
    discovery_match=("P2",),
)


XTOOL_P2S_WSV2 = XtoolDeviceModel(
    model_id="P2S",
    name="xTool P2S",
    protocol_class=P2SWSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_mode_switch=True,
    has_uv_fire=True,
    has_gyro=True,
    has_camera=True,
    camera_names=("overview", "closeup"),  # P2S retains the V1 dual-camera shape
    has_camera_exposure=True,
    has_digital_lock=True,
    has_distance_measure=True,
    has_fill_light=True,
    has_ir_led=True,
    has_laser_head_position=True,
    has_water_cooling=True,  # 55W CO2 glass tube — water tank + antifreeze
    has_runtime_stats=True,  # P2S bundle exposes standbyTime
    has_tool_stats=True,
    has_button_event=True,   # P2S bundle defines SHORT_PRESS push handler
    firmware_content_id="xTool-p2s-firmware",
    firmware_machine_type="MXP",
    protocol_version="V2",
    discovery_match=("P2S",),
)


XTOOL_P3_WSV2 = XtoolDeviceModel(
    model_id="P3",
    name="xTool P3",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    # No water readings: Studio's P3 extension reads none, the chiller
    # reports only its COOL_WATER_MACHINE alarms.
    has_camera=True,
    # The firmware lists far (overview), near (close), upside and
    # downside. Studio's live monitor shows far (front view) and upside
    # (side view); it takes photos of near and upside with
    # /v1/camera/image, and of far only through its measuring algorithm,
    # so the overview's picture comes from its live video. The H.264
    # comes on the media_stream socket, as on the X1.
    camera_names=("overview", "closeup", "side"),
    has_live_video=True,
    live_video_names=(("overview", "far"), ("side", "upside")),
    camera_photo_streams=(("closeup", "near"), ("side", "upside")),
    camera_stills_from_live=("overview",),
    laser_position_put=True,
    has_camera_exposure=True,
    has_digital_lock=True,
    has_distance_measure=True,
    has_fill_light=True,
    has_runtime_stats=True,  # P3 bundle exposes standbyTime
    has_tool_stats=True,
    firmware_content_id="xTool-p3-firmware",
    firmware_machine_type="MXP",
    protocol_version="V2",
    discovery_match=("P3",),
    has_md_mode=True,
    # Studio ``checkSupportMD``: Access control only on the EU low-cost units
    access_control_machine_styles=("lowCost_europe",),
)


XTOOL_METALFAB_WSV2 = XtoolDeviceModel(
    model_id="METALFAB",
    name="xTool MetalFab",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_gyro=True,
    has_camera=True,
    camera_names=("main", "deep"),  # HJ003 bundle exposes dual main + deep cameras
    has_camera_exposure=True,
    has_laser_head_position=True,
    has_fill_light=True,
    has_water_cooling=True,  # industrial water chiller for 1200W fiber laser
    has_workhead_id=True,    # quick-release welding gun head
    firmware_content_id="xTool-hj003-firmware",
    firmware_machine_type="MHJ",
    protocol_version="V2",
    discovery_match=("METALFAB", "HJ003"),
)


# Retail Marker (GS008) — added in xTool Studio v1.7.23.
# WS-V2 family, very similar capability set to the F2 family but
# without the dual-channel fill-light and without the depth camera.
# Capability flags conservative — bundle confirms camera (main only),
# fill-light, flame alarm, beep, mode switch, laser_head, smokeFan,
# airassistV2 BT accessory, machine_lock; everything else stays off
# until a real device confirms.
XTOOL_RETAIL_MARKER_WSV2 = XtoolDeviceModel(
    model_id="RetailMarker",
    name="xTool Retail Marker",
    protocol_class=WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_camera=True,
    camera_names=("main",),
    has_camera_exposure=True,
    has_fill_light=True,
    fill_light_device_min=20,  # Studio GS008 bundle Q7 transform
    has_ir_led=True,  # single mention in bundle — leave on; entity is gated to a usable read
    firmware_content_id="xTool-retail-marker-firmware",
    protocol_version="V2",
    discovery_match=("GS008", "RetailMarker"),
)


XTOOL_APPAREL_PRINTER_WSV2 = XtoolDeviceModel(
    model_id="DT001",
    name="xTool Apparel Printer",
    protocol_class=DT001WSV2Protocol,
    accessory_link="linkMotion",
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_move_stop=True,
    has_camera=True,  # 16MP AI camera for nozzle calibration
    has_inkjet_sensors=True,
    has_powder_loop=True,
    has_runtime_stats=True,  # DT001 bundle exposes standbyTime
    has_tool_stats=True,
    # Inkjet DTF device — no laser, no flame alarm, no smoke extraction.
    firmware_content_id="xTool-apparelprinter-firmware-1.5",
    firmware_machine_type="MDT",
    protocol_version="V2",
    discovery_match=("DT001",),
)


# Apparel Printer Plus (DT003): Studio's DT003 bundle uses the DT001
# routes, without the powder loop, the speaker and the ink-stack
# calibration.
XTOOL_APPAREL_PRINTER_PLUS_WSV2 = XtoolDeviceModel(
    model_id="DT003",
    name="xTool Apparel Printer Plus",
    protocol_class=DT001WSV2Protocol,
    accessory_link="linkDongle",
    coordinator_class=WSV2Coordinator,
    has_beeper=True,
    has_move_stop=True,
    has_camera=True,
    has_inkjet_sensors=True,
    has_runtime_stats=True,
    has_tool_stats=True,
    firmware_content_id="xTool-apparel-printer-plus-firmware",
    firmware_machine_type="MDT",
    protocol_version="V2",
    discovery_match=("DT003",),
)


# xTool M2 (model_id JS002) — added in Studio v1.7.23.
#
# Multi-tool device: laser head + inkjet head (verified from
# firmware manifest — 4 controllers: MR536 main MCU plus separate
# InkjetController / LaserController / MotionController). The
# inkjet entity surface is deferred until a real M2 retest
# confirms ``/v1/project/inkjet/*`` response shapes — the bundle
# strings list the routes but not the payload fields. v2.5.14
# ships the core monitor + control surface (status, cover, camera,
# job control) and leaves ``has_inkjet`` as a forward-compat
# capability flag.
XTOOL_M2_WSV2 = XtoolDeviceModel(
    model_id="M2",
    name="xTool M2",
    protocol_class=M2WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_camera=True,
    # JS002 bundle exposes ``far`` (global / overview), ``near``
    # (local / close camera), and ``side`` (process-side view). Order
    # is the Studio bundle order; UI lists them in this order too.
    camera_names=("far", "near", "side"),
    has_fill_light=True,
    has_air_assist_state=True,
    has_smoking_fan=True,
    has_cover_sensor=True,
    has_laser_head_position=True,
    has_head_temperature=True,
    has_riser=True,
    has_inkjet=True,
    has_beeper=True,
    has_flame_alarm=True,
    has_wifi_info=True,
    # Fed by GET /v1/project/process/statistics (JS002 bundle route
    # ``workingInfo``). Populates last_job_time / working_seconds /
    # standby_seconds / session_count.
    has_runtime_stats=True,
    has_tool_stats=True,
    # M2's accessory topology is /v1/platform/accessories/list, not
    # the F-family's /v1/parts/control passthrough. Until the M2
    # accessory listing is wired properly the coordinator's
    # generic M9098 poll would 404 every tick — skip it entirely
    # by opting out of the F-family accessory poll.
    has_bt_accessories=False,
    # Read from the list alone, with each accessory's last report.
    has_listed_accessories=True,
    firmware_content_id="xTool-m2-firmware",
    firmware_machine_type="JS002",
    # Studio's xcs-extension manifest classifies M2 as
    # protocolVersion:"V2", channelType:"socket" — i.e. the
    # standard V2 multi-channel WS framework on port 28900.
    protocol_version="V2",
    discovery_match=("JS002", "M2"),
)


# xTool O1 Omni Printer (model_id DT002) — UV / DTG printer, V2-only
# (Studio ext.json: ``protocolVersion:"V2"``, ``channelType:"socket"``
# for both USB and WIFI, ``machineType:"PRINT"``). Verified against a
# live O1 on firmware 40.101.013.01.ht1. Status, consumables, doors,
# environment, queue, alarms and the firmware-update check, plus
# Studio's print controls. No camera entity — the O1's
# Pixel-Scan system is a CIS line scanner, not a live camera.
XTOOL_O1_OMNI_WSV2 = XtoolDeviceModel(
    model_id="DT002",
    name="xTool O1 Omni Printer",
    protocol_class=DT002WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    # Top lid → the shared Cover binary sensor (True = open).
    has_cover_sensor=True,
    has_ink_cartridges=True,
    has_ambient_sensors=True,
    # Working / standby / UV lamp time from /v1/project/device/config/all,
    # last finished job's duration from the task history.
    has_lifetime_counters=True,
    # Its own job buttons and settings (has_print_controls), not the
    # shared WS-V2 ones, whose routes and config keys the O1 lacks.
    is_read_only=True,
    has_print_controls=True,
    # Alarm list is mostly door / cartridge / tank notices.
    has_generic_alarms=True,
    has_bt_accessories=False,
    firmware_content_id="xTool-dt002-firmware",
    firmware_machine_type="DT002",
    protocol_version="V2",
    # V2 discovery reports deviceCode "DT002" and deviceName
    # "xTool Omni Printer O1".
    discovery_match=("DT002", "Omni Printer O1"),
)


# xTool X1 (JS001): 55 W CO2 gantry with a flying galvo head, laser
# modules, an optional conveyor feeder. V2 only (Studio ext.json:
# ``protocolVersion:"V2"``). Checked on an X1 with firmware
# 40.140.003.01.ht18; see X1WSV2Protocol.
XTOOL_X1_WSV2 = XtoolDeviceModel(
    model_id="X1",
    name="xTool X1",
    protocol_class=X1WSV2Protocol,
    coordinator_class=WSV2Coordinator,
    has_camera=True,
    # The two cameras Studio takes photos with (``captureImage``:
    # ``far`` and ``near``). The laser lists ``side`` and ``ldm`` too:
    # ``side`` answers with a black picture, ``ldm`` (the laser distance
    # meter) with ``snap failed``.
    camera_names=("far", "near"),
    # The close-up camera's sensor lies on its side: the 4208 x 3120 photo
    # it sends is upright a quarter turn counter-clockwise (checked on an X1).
    camera_quarter_turns=(("near", 1),),
    has_live_video=True,
    # Studio sets left and right at 0-100 and the close-up light in
    # tenths of a percent, at most 500 (its 10-50 % setting).
    named_fill_lights=(("left", 100, 100), ("right", 100, 100), ("near", 1000, 500)),
    has_cover_sensor=True,
    has_safety_key=True,
    has_xy_position=True,
    has_process_statistics=True,
    has_feeder=True,
    has_feeder_control=True,
    has_trial_run_check=True,
    has_laser_modules=True,
    has_wifi_signal=True,
    has_exhaust_fan_speed=True,
    has_flame_sensitivity=True,
    # Alarms are any of Studio's X1 alarm codes; the fire alarm (1001)
    # fires the fire warning.
    has_generic_alarms=True,
    has_fire_alarm_code=True,
    # The X1 lists its accessories itself (the AP2 over Bluetooth, the
    # Fire Safety Set 2 wired) and passes M-codes to them by id.
    has_bt_accessories=False,
    has_platform_accessories=True,
    firmware_content_id="xTool-X1-firmware",
    firmware_machine_type="JS001",
    protocol_version="V2",
    # V2 discovery reports deviceCode "JS001" and deviceName
    # "xTool_X1_<suffix>".
    discovery_match=("JS001", "X1"),
)


WSV2_MODELS: tuple[XtoolDeviceModel, ...] = (
    XTOOL_F1_WSV2,
    XTOOL_F1_ULTRA_WSV2,
    XTOOL_F1_ULTRA_V2_WSV2,
    XTOOL_F1_LITE_WSV2,
    XTOOL_F2_WSV2,
    XTOOL_F2_ULTRA_WSV2,
    XTOOL_F2_ULTRA_SINGLE_WSV2,
    XTOOL_F2_ULTRA_UV_WSV2,
    XTOOL_F2_ULTRA_UV_CLASS1_WSV2,
    XTOOL_RETAIL_MARKER_WSV2,
    # XTOOL_M1_WSV2,  # M1 is V1-only per Studio v1.7.23 manifest
    XTOOL_M1_ULTRA_WSV2,
    # XTOOL_P2_WSV2,  # P2 is V1-only per Studio v1.7.23 manifest — V2 probe never succeeds against real P2 hardware
    XTOOL_P2S_WSV2,
    XTOOL_P3_WSV2,
    XTOOL_METALFAB_WSV2,
    XTOOL_APPAREL_PRINTER_WSV2,
    XTOOL_APPAREL_PRINTER_PLUS_WSV2,
    XTOOL_M2_WSV2,
    XTOOL_O1_OMNI_WSV2,
    XTOOL_X1_WSV2,
)
