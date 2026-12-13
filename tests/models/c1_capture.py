"""What a real xTool C1 answered, and a protocol that answers the same.

Captured 2026-12-13 from a C1 (DQ003) on firmware 1.0.0 (UCP,
Connect-RPC on port 23333), idle after two jobs from Studio: an inkjet
print followed by a fine cut, and a fine cut alone. The serial number,
device ID and name are replaced; artifact digests and sampling times
are left out.
"""

from __future__ import annotations

from typing import Any

from custom_components.xtool.protocols.ucp.protocol import UcpProtocol, UcpRequestError

SERIAL = "MXTEST0001C1"
HOST = "192.0.2.24"
FIRMWARE = "1.0.0"
NAME = "xTool_C1_000000"
DEVICE_ID = "10000000000000001"
READ_MASK = "id,name,status,firmwareVersion,capability.device.sn"

# ``DeviceService/ListDevices`` with READ_MASK and a session.
DEVICES = {
    "devices": [
        {
            "id": DEVICE_ID,
            "name": NAME,
            "status": "DEVICE_STATUS_IDLE",
            "firmwareVersion": FIRMWARE,
            "capability": {"device": {"sn": SERIAL}},
        }
    ],
    "total": 1,
    "limit": 10,
}

# The same request without a session: no status, no firmware.
ANONYMOUS_DEVICES = {
    "devices": [{"id": DEVICE_ID, "name": NAME, "capability": {"device": {"sn": SERIAL}}}],
    "total": 1,
    "limit": 10,
}

_RUNTIME = {
    "deviceId": "unknown",
    "labels": {
        "runtime.snapshot_phase": "submission",
        "runtime.versions": "auto-process:V0.11.2+kernel:V01.00.36+schemas:V0.11.1",
    },
    "origin": "JOB_ORIGIN_UPPER_COMPUTER",
}

_FINE_CUT_PARAMS = {
    "alignmentOffset": {"x": 15.82, "y": 30.4},
    "angleOffset": 0.5,
    "bSpeed": 40,
    "closeOffset": 1,
    "convexEdgeMinLen": 0.6,
    "convexInsideOut": False,
    "convexMinTurnDeg": 160,
    "cutMode": "halfCut",
    "cutPressure": 4.97,
    "cutValue": 120,
    "emptySpeed": 509,
    "fineCutAdvanced": True,
    "liftAngleInner": 180,
    "materialColor": "NONE",
    "materialId": 4053,
    "priority": 2,
    "processHead": "FINE_CUT",
    "processIgnore": False,
    "processTool": 1,
    "processingTechnology": "cut",
    "processingType": "DQ_FINE_CUT",
    "repeat": 1,
    "speed": 509,
    "test_z": 60,
}

# An inkjet print, then a fine cut: one job of two steps.
PRINT_AND_CUT_JOB = {
    "jobId": "66ee750c-5bb1-414a-8b5c-d171d598646d",
    "plan": {
        "steps": [
            {
                "intent": "print",
                "mode": "raster",
                "traitId": "process.inkjet@1",
                "operation": "Execute",
                "params": {
                    "alignmentOffset": {"x": 64.93, "y": 83.77},
                    "bitmapMode": "grayscale",
                    "bleedLine": 0,
                    "colorDensity": 100,
                    "cutPressure": 0,
                    "dpiSelect": "720DPI*1200DPI",
                    "eclosion": 0,
                    "materialColor": "NONE",
                    "materialId": 4053,
                    "notResize": True,
                    "overscanDist": 18,
                    "printEffect": "vivid",
                    "printMode": 0,
                    "printPass": 8,
                    "priority": 1,
                    "processHead": "PRINTER",
                    "processIgnore": False,
                    "processingTechnology": "inkPrint",
                    "processingType": "INK_PRINT",
                    "repeat": 1,
                    "speed": 352.8,
                },
                "artifact": {"type": "zip", "path": "artifact:86adb347-196e-4c32-81a6-06442e376054", "metadata": {}},
            },
            {
                "index": 1,
                "intent": "fine_cut",
                "mode": "vector",
                "traitId": "process.cutting@1",
                "operation": "Execute",
                "params": _FINE_CUT_PARAMS,
                "expectedTool": {"slot": "B", "typeName": "fine_cut_knife"},
                "artifact": {"type": "gcode", "path": "artifact:77e0f36c-e2de-4430-b9cc-8a5137a5afe2", "metadata": {}},
            },
        ]
    },
    "workflowState": {
        "currentStep": 1,
        "totalSteps": 2,
        "steps": [
            {"intent": "print", "mode": "raster", "status": "STEP_SUCCEEDED", "progress": 1, "elapsedSec": 153},
            {
                "intent": "fine_cut", "mode": "vector", "status": "STEP_SUCCEEDED", "progress": 1,
                "reason": "executing motion", "elapsedSec": 6,
            },
        ],
        "context": {"job_id": "66ee750c-5bb1-414a-8b5c-d171d598646d"},
    },
    "status": "JOB_SUCCEEDED",
    "progress": 1,
    "createdAt": "2026-12-13T11:02:20.032157462Z",
    "startedAt": "2026-12-13T11:02:51.843644706Z",
    "finishedAt": "2026-12-13T11:06:07.138304839Z",
    "firstRunningAt": "2026-12-13T11:02:51.843652039Z",
    "metadata": _RUNTIME,
    "planSource": "PLAN_SOURCE_UPPER_COMPUTER",
}

CUT_JOB = {
    "jobId": "fd4e4194-a622-460b-be0e-1218e1502ec4",
    "plan": {
        "steps": [
            {
                "intent": "fine_cut",
                "mode": "vector",
                "traitId": "process.cutting@1",
                "operation": "Execute",
                "params": {**_FINE_CUT_PARAMS, "alignmentOffset": {"x": 15.82, "y": 30.31}, "materialId": 1208},
                "artifact": {"type": "gcode", "path": "artifact:7aaabb7f-390a-4442-92ef-ee761252ad1a", "metadata": {}},
            }
        ]
    },
    "workflowState": {
        "totalSteps": 1,
        "steps": [
            {
                "intent": "fine_cut", "mode": "vector", "status": "STEP_SUCCEEDED", "progress": 1,
                "reason": "executing motion", "elapsedSec": 84,
            }
        ],
        "context": {"job_id": "fd4e4194-a622-460b-be0e-1218e1502ec4"},
    },
    "status": "JOB_SUCCEEDED",
    "progress": 1,
    "createdAt": "2026-12-13T10:10:15.417121901Z",
    "startedAt": "2026-12-13T10:10:42.625590247Z",
    "finishedAt": "2026-12-13T10:12:07.499983935Z",
    "firstRunningAt": "2026-12-13T10:10:42.625594914Z",
    "metadata": _RUNTIME,
    "planSource": "PLAN_SOURCE_UPPER_COMPUTER",
}

# ``JobServiceV2/ListJobs``: newest first.
JOBS = [PRINT_AND_CUT_JOB, CUT_JOB]

# ``PairingService/Pair`` with a token the C1 knows.
PAIR_AUTHORIZED = {"authState": "AUTH_STATE_TOKEN_AUTHORIZED", "token": "xk_1", "sessionToken": "xks_1"}


class FakeC1(UcpProtocol):
    """Answers the RPCs as the captured C1 did, by method."""

    def __init__(self, host: str = HOST) -> None:
        super().__init__(host)
        self.device: dict[str, Any] = dict(DEVICES["devices"][0])
        self.jobs: list[dict[str, Any]] = list(JOBS)
        self.pair_reply: dict[str, Any] = dict(PAIR_AUTHORIZED)
        self.calls: list[tuple[str, dict[str, Any], bool]] = []
        self.expired = False

    async def _post(self, method: str, body: dict[str, Any], *, auth: bool) -> dict[str, Any]:
        self.calls.append((method, body, auth))
        if method == "PairingService/Pair":
            return self.pair_reply
        if self.expired:
            self.expired = False
            raise UcpRequestError(method, 401, "unauthenticated")
        if method == "DeviceService/ListDevices":
            if not auth:
                return ANONYMOUS_DEVICES
            return {**DEVICES, "devices": [self.device]}
        if method == "JobServiceV2/ListJobs":
            return {"jobs": self.jobs[: body.get("limit", 10)], "total": 12}
        raise AssertionError(method)
