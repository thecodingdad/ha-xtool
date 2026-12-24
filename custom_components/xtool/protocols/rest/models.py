"""Model registry entries for the REST family."""

from __future__ import annotations

from ..base import XtoolDeviceModel

from .coordinator import P2Coordinator, RestCoordinator
from .p2 import P2Protocol
from .protocol import RestProtocol, RestProtocolF1V1, RestProtocolM1Legacy

XTOOL_M1 = XtoolDeviceModel(
    model_id="M1",
    name="xTool M1",
    protocol_class=RestProtocolM1Legacy,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_fill_light=True,
    has_mode_switch=True,
    has_cpu_temp=True,
    has_task_progress=True,
    single_camera_snap_path="/snap?stream=0",
    firmware_content_id="xTool-m1-firmware",
    firmware_flash_strategy="m1_four_step",
)

XTOOL_M1_ULTRA = XtoolDeviceModel(
    model_id="M1Ultra",
    name="xTool M1 Ultra",
    protocol_class=RestProtocol,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_fill_light=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_z_temp=True,
    has_tool_heads=True,
    has_cpu_fan=True,
    has_uv_fire=True,
    has_gyro=True,
    has_runtime_stats=True,
    has_button_event=True,
    firmware_content_id="xTool-m1-ultra-firmware",
    firmware_machine_type="MLM",
)

XTOOL_P2 = XtoolDeviceModel(
    model_id="P2",
    name="xTool P2",
    # Studio's push channel on port 8081 alongside the REST API
    protocol_class=P2Protocol,
    coordinator_class=P2Coordinator,
    has_button_event=True,  # BUTTON pushes
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_camera=True,
    has_lid_sensor=True,
    has_ir_led=True,
    has_digital_lock=True,
    has_distance_measure=True,
    has_camera_exposure=True,
    has_laser_head_position=True,
    has_mode_switch=True,
    has_fill_light=True,
    has_gyro=True,
    has_water_cooling=True,  # 55W CO2 glass tube — water tank + antifreeze
    # Studio: stream 0 is the overview (global) camera, 1 the close (local) one
    camera_names=("overview", "closeup"),
    # Studio's P2 extension: globalScale 4 and localScale 20 pixels per mm
    # of the straightened 2440 x 1220 and 2800 x 2000 images
    camera_calibrations=(
        ("overview", "global_calib.json", 4.0, (610.0, 305.0)),
        ("closeup", "local_calib.json", 20.0, (140.0, 100.0)),
    ),
    camera_crop_from_origin=("overview",),
    firmware_content_id="xTool-p2-firmware",
    firmware_machine_type="MXP",
)

XTOOL_P2S = XtoolDeviceModel(
    model_id="P2S",
    name="xTool P2S",
    # The P2's API and push channel: Studio's P2S extension reads the same
    # endpoints, and a P2S (firmware 40.22.009) answers every P2 read
    protocol_class=P2Protocol,
    coordinator_class=P2Coordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_camera=True,
    has_lid_sensor=True,
    has_ir_led=True,
    has_digital_lock=True,
    has_distance_measure=True,
    has_camera_exposure=True,
    has_laser_head_position=True,
    has_mode_switch=True,
    has_fill_light=True,
    # No has_uv_fire: the P2 path does not read /peripheral/uv_fire_sensor
    # (Studio's P2S extension neither; a P2S answers null). Flames arrive
    # as FIRE_RECOGNITION pushes and alarms, as on the P2
    has_gyro=True,
    has_water_cooling=True,  # 55W CO2 glass tube — water tank + antifreeze
    has_runtime_stats=True,
    has_button_event=True,
    camera_names=("overview", "closeup"),
    # Studio's P2S extension uses the P2's straightened image sizes and scales
    camera_calibrations=(
        ("overview", "global_calib.json", 4.0, (610.0, 305.0)),
        ("closeup", "local_calib.json", 20.0, (140.0, 100.0)),
    ),
    camera_crop_from_origin=("overview",),
    firmware_content_id="xTool-p2s-firmware",
    firmware_machine_type="MXP",
)

XTOOL_P1 = XtoolDeviceModel(
    model_id="P1",
    name="xTool Laserbox",
    protocol_class=RestProtocolM1Legacy,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    firmware_content_id="xTool-p1-firmware",
)

XTOOL_F1 = XtoolDeviceModel(
    model_id="F1",
    name="xTool F1",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_cover_sensor=True,
    has_machine_lock=True,
    has_mode_switch=True,
    # F1 (basic / portable galvo) has no camera, no fill-light, no
    # gantry — it's a galvo head with laser-based preview path. Removed
    # has_camera_exposure / has_laser_head_position / has_fill_light
    # which were inherited from the F1 Ultra model definition.
    firmware_content_id="xTool-f1-firmware",
)

XTOOL_F1_ULTRA = XtoolDeviceModel(
    model_id="F1Ultra",
    name="xTool F1 Ultra",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera=True,
    has_camera_exposure=True,
    has_fire_record=True,
    has_laser_head_position=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_uv_fire=True,
    has_gyro=True,
    has_display_screen=True,
    has_cover_sensor=True,
    # F1 Ultra uses internal/passive cooling (galvo MOPA fiber + diode);
    # no water-cooling loop per xTool support docs. Water-cooling flag
    # is reserved for the CO2 line (P2 / P2S / P3).
    firmware_content_id="xTool-f1-ultra-firmware-1.5",
    firmware_machine_type="MXF",
)

XTOOL_GS005 = XtoolDeviceModel(
    model_id="GS005",
    name="xTool F1 Lite",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_machine_lock=True,
    firmware_content_id="xTool-f1-lite-firmware",
    firmware_machine_type="MXF",
)

# xTool MetalFab — fiber-laser metal welding/cutting station (extId HJ003,
# 1200 W fiber laser). REST family. Reports `weld_machine` accessory + GD470
# motion + RK3568 main MCU. Capabilities and protocol metadata extracted
# from the xTool Studio Windows app's `exts.zip/HJ003/index.js` and a real
# device dump in https://github.com/BassXT/xtool/issues/18:
#
#   - firmware_content_id: "xTool-hj003-firmware"  (newer xTool Studio prefix)
#   - firmware machine_type: "MHJ"  (used in the /upgrade_version handshake)
#   - REST endpoints exposed: /peripheral/{laser_head, fill_light, gap,
#     drawer, airassistV, param}, /device/{machineInfo, runningStatus,
#     workingInfo, accessory/control}, /processing/{upload, progress, …}.
XTOOL_P3 = XtoolDeviceModel(
    model_id="P3",
    name="xTool P3",
    protocol_class=RestProtocol,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_camera=True,
    has_camera_exposure=True,
    has_distance_measure=True,
    has_digital_lock=True,
    has_fill_light=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_water_cooling=True,  # peripheral/water_temp+water_flow seen
    has_runtime_stats=True,
    firmware_content_id="xTool-p3-firmware",
    firmware_machine_type="MXP",
)

# F2 (GS006) — successor to F1, basic 60 W diode/fiber laser station.
XTOOL_F2 = XtoolDeviceModel(
    model_id="F2",
    name="xTool F2",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera_exposure=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    firmware_content_id="xTool-f2-firmware",
    firmware_machine_type="MXF",
)

# F2 Ultra (GS004-CLASS-4) — Class-4 enclosed station with safety + emergency stop.
XTOOL_F2_ULTRA = XtoolDeviceModel(
    model_id="F2Ultra",
    name="xTool F2 Ultra",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera=True,
    has_camera_exposure=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    firmware_content_id="xTool-f2-ultra-firmware",
    firmware_machine_type="MXF",
)

# F2 Ultra Single (GS007-CLASS-4) — single-laser variant.
XTOOL_F2_ULTRA_SINGLE = XtoolDeviceModel(
    model_id="F2UltraSingle",
    name="xTool F2 Ultra (Single)",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera=True,
    has_camera_exposure=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    firmware_content_id="xTool-f2-ultra-single-firmware",
    firmware_machine_type="MXF",
)

# F2 Ultra UV (GS009-CLASS-4) — UV laser variant.
XTOOL_F2_ULTRA_UV = XtoolDeviceModel(
    model_id="F2UltraUV",
    name="xTool F2 Ultra UV",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera=True,
    has_camera_exposure=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_ir_led=True,
    # Air-pump V2 + UV fire sensor are BT-paired accessories, not
    # built-in peripherals — see WS-V2 sibling.
    firmware_content_id="xTool-f2-ultra-uv-firmware",
    firmware_machine_type="MXF",
)

# F1 Ultra V2 (GS003) — Class-1 safe variant of F1 Ultra (newer firmware bundle).
XTOOL_F1_ULTRA_V2 = XtoolDeviceModel(
    model_id="GS003",
    name="xTool F1 Ultra V2",
    protocol_class=RestProtocolF1V1,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_camera=True,
    has_camera_exposure=True,
    has_fire_record=True,
    has_laser_head_position=True,
    has_fill_light=True,
    has_machine_lock=True,
    has_mode_switch=True,
    has_uv_fire=True,
    has_gyro=True,
    has_display_screen=True,
    has_cover_sensor=True,
    has_ir_led=True,
    # No water cooling — fiber + diode galvo, internal/passive cooling.
    firmware_content_id="xTool-f1-ultra-class1-firmware-1.5",
    firmware_machine_type="MXF",
)

# Apparel Printer (DT001) — DTG/DTF printer with ink/water/heater peripherals.
# Doesn't fit the laser-centric capability flags well; kept for discovery
# completeness so the device shows up with status/firmware sensors.
XTOOL_APPAREL_PRINTER = XtoolDeviceModel(
    model_id="DT001",
    name="xTool Apparel Printer",
    protocol_class=RestProtocolF1V1,
    accessory_link="linkMotion",
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_move_stop=True,
    has_camera=True,  # 16MP AI camera for nozzle calibration
    has_runtime_stats=True,
    has_powder_loop=True,
    # Inkjet DTF device — no laser, no flame alarm, no smoke extraction.
    firmware_content_id="xTool-apparelprinter-firmware-1.5",
    firmware_machine_type="MDT",
)

# Apparel Printer Plus (DT003): the DT001 routes, without the powder
# loop, the speaker and the ink-stack calibration (Studio's DT003 bundle).
XTOOL_APPAREL_PRINTER_PLUS = XtoolDeviceModel(
    model_id="DT003",
    name="xTool Apparel Printer Plus",
    protocol_class=RestProtocolF1V1,
    accessory_link="linkDongle",
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_move_stop=True,
    has_camera=True,
    has_runtime_stats=True,
    firmware_content_id="xTool-apparel-printer-plus-firmware",
    firmware_machine_type="MDT",
)

XTOOL_METALFAB = XtoolDeviceModel(
    model_id="METALFAB",
    name="xTool MetalFab",
    protocol_class=RestProtocol,
    coordinator_class=RestCoordinator,
    has_beeper=True,
    has_flame_alarm=True,
    has_move_stop=True,
    has_smoking_fan=True,
    has_z_axis=True,
    has_drawer=True,
    has_cover_sensor=True,
    has_lid_sensor=True,
    has_camera=True,
    has_camera_exposure=True,
    has_laser_head_position=True,
    has_fill_light=True,
    has_mode_switch=True,
    has_air_assist_state=True,
    has_gyro=True,
    has_water_cooling=True,  # industrial water chiller for 1200W fiber laser
    has_workhead_id=True,    # quick-release welding gun head
    firmware_content_id="xTool-hj003-firmware",
    firmware_machine_type="MHJ",
)
