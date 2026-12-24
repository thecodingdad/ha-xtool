"""What a real xTool P2S answered, and a request handler that answers the same.

Captured 2026-12-24 from a P2S (MXP, sub-type 004) on V1 firmware
40.22.009.2020.01.ht5, idle with the lid closed, a day after its coolant
fell below about 10 C: ``WATER_TMP``/``VALUE_WARNNING``/``LOW`` is still
listed although the water is back at 10.9 C. Every read the P2 path makes
answered as a P2 does. The serial number, MAC, name and address are replaced.
"""

from __future__ import annotations

from typing import Any

SERIAL = "MXPKTEST0001P2S"
FIRMWARE = "40.22.009.2020.01.ht5"

COOLANT_LOW = {"info": "LOW", "level": "warnning", "module": "WATER_TMP", "type": "VALUE_WARNNING"}

GET_REPLIES: dict[str, Any] = {
    "/device/runningStatus": {
        "alarmInfo": {
            "alarm": [
                {
                    "info": "LOW",
                    "level": "warnning",
                    "module": "WATER_TMP",
                    "type": "VALUE_WARNNING",
                },
            ],
            "desc": "The system runs all the warnings that have occurred",
        },
        "cpuTemp": 27,
        "curAlarmInfo": {
            "alarm": [
                {
                    "info": "LOW",
                    "level": "warnning",
                    "module": "WATER_TMP",
                    "type": "VALUE_WARNNING",
                },
            ],
            "desc": "Warnings that exist while the system is running",
        },
        "curMode": {
            "desc": "",
            "mode": "P_IDLE",
            "subMode": "",
            "taskId": "bb7aa08a-f83a-4e92-8e16-fe32dc568dca",
        },
        "devTime": "2026-12-24 09:00:03",
    },
    "/processing/progress": {
        "time": 0,
        "total": 100,
        "value": 0,
    },
    "/peripheral/gap": {
        "state": "off",
    },
    "/peripheral/drawer": {
        "state": "off",
    },
    "/peripheral/digital_lock": {
        "curClose": 0.0,
        "curOpen": 0.0,
        "limit_state": "off",
        "state": "off",
    },
    "/peripheral/fill_light": [
        {
            "idx": 1,
            "value": 0,
        },
        {
            "idx": 2,
            "value": 255,
        },
        {
            "idx": 3,
            "value": 255,
        },
    ],
    "/peripheral/ir_led": {
        "ir2": "off",
    },
    "/peripheral/cooling_fan?action=get": {
        "fan_a": 0.11999999731779099,
        "fan_b": 0.14000000059604645,
        "fan_c": 0.12999999523162842,
        "state": "on",
    },
    "/peripheral/smoking_fan?action=get": {
        "current": 14.479999542236328,
        "in_place": "in",
        "state": "off",
    },
    "/peripheral/water_pump?action=get": {
        "current": 0.0,
        "state": "on",
    },
    "/peripheral/water_tmp?action=get": {
        "value": 10.9399995803833,
    },
    "/peripheral/water_flow?action=get": {
        "value": 105,
    },
    "/peripheral/gyro?action=get": {
        "acc_x": -0.08999999612569809,
        "acc_y": 0.20999999344348907,
        "acc_z": -8.9399995803833,
        "gyro_x": 0.0,
        "gyro_y": 0.0,
        "gyro_z": 0.0,
        "pitch": 0.550000011920929,
        "roll": -1.350000023841858,
        "yaw": 0.0,
    },
    "/device/workingInfo": {
        "fireboxV1_5Used": True,
        "numOfflineWorking": 0,
        "numOnlineWorking": 254,
        "timeModeWorking": 74913,
        "timeSystemWork": 529200,
    },
    "/device/machineInfo": {
        "deviceName": "xTool_P2S_005301",
        "firmware": {
            "accessories": {
                "bluetooth_dongle_gr5513_app": "",
                "firebox_esp32_app": "",
                "firebox_esp32v1_5_app": "",
                "firebox_gdl235_v2_app": "",
                "pipeline_fan_gd330_app": "",
                "pipeline_fan_gd330_v3_app": "",
                "purifier_gd303_v3_app": "",
                "purifier_gd350_v2_app": "",
                "uv_sensor_wb031_app": "",
            },
            "build_time": "Sep 18 2025,14:19:35",
            "package_version": "40.22.009.2020.01.ht5",
            "version": {
                "master_h3_img": "40.22.001.2020.02.ht3",
                "master_h3_laserservice": "40.22.009.2020.01.ht5",
                "motion_gd450_app": "40.22.001.2121.01.V14",
                "ui_gd330_app": "40.22.002.2222.01.V06",
                "wcb_gd330_app": "40.22.001.2322.01.V01",
            },
        },
        "hardware": {
            "h3": "V1",
            "motion_gd450": "0.00",
            "ui_gd330": "0.00",
            "wcb_gd330": "0.00",
        },
        "hardwareVersion": 0.0,
        "ip": {
            "eth0-0-ip": "169.254.2.1",
            "eth0-ip": "192.0.2.10",
            "usb0-ip": "201.234.3.1",
        },
        "laserPower": 55,
        "laserType": "CO2",
        "mac": "00:00:5E:00:53:01",
        "machineSubType": "004",
        "machineType": "P2S",
        "sn": "MXPKTEST0001P2S",
        "usbKey": "valid",
    },
}

POST_REPLIES: dict[str, Any] = {
    "/config/get": {
        "beepEnable": True,
        "drawerCheck": False,
        "fillLightBrightness": 100,
        "flameAlarm": True,
        "flameAlarmLevel1": False,
        "flameLevelHLSelect": 1,
        "flameSensitivity": 7,
        "laserMeasureOffset": "X63.9Y1.8Z137.1",
        "motionPowerCut": "M37S7",
        "offlineOptionModeEnable": True,
        "offlineProtoModeEnable": True,
        "offlineProtoProModeEnable": True,
        "purifierEnable": True,
        "purifierTimeout": 5,
        "taskId": "bb7aa08a-f83a-4e92-8e16-fe32dc568dca",
    },
    "/peripheral/laser_head": {
        "a": 0.0,
        "u": 0.0,
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
    },
}


class FakeP2S:
    """Answers the P2 path's REST reads as the captured P2S did."""

    def __init__(self) -> None:
        self.reads: list[str] = []

    async def get_json(self, path: str, timeout: float = 5.0) -> Any:
        self.reads.append(path)
        return GET_REPLIES.get(path)

    async def post_json(self, path: str, data: Any = None, timeout: float = 5.0) -> Any:
        self.reads.append(path)
        return POST_REPLIES.get(path)
