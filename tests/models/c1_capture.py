"""What a real xTool C1 (DQ003) answered, and a C1 that answers the same.

Captured 2026-11-28 from a C1 with firmware V0.11.2 (auto-process
V0.11.2, kernel V01.00.36), idle then asleep, lid closed, no material
loaded, the print head in slot A and the fine-cut knife in slot B; then
the lid, the button (pressed, double clicked, held), material fed in
and the settings from its event stream, and its job list (no job was run). The device id, serial number,
MAC addresses, Wi-Fi name and addresses are replaced.

The three additional diagnostic getters replay separately captured, curated
responses from ``c1_diagnostics_capture.json`` (another C1, 2026-11-29).
This composite transport fixture is not a single-device, single-time snapshot.
"""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

from custom_components.xtool.protocols.ucp.protocol import (
    AUTH_AUTHORIZED,
    AUTH_WAITING_BUTTON,
    UCP_INVOKE,
    UCP_JOB_CONTROL,
    UCP_LIST_DEVICES,
    UCP_LIST_JOBS,
    UCP_PAIR,
    UCP_SUBSCRIBE,
    UCP_WATCH_PAIRING,
    UcpProtocol,
)

SERIAL = "MXTESTC10001"
DEVICE_ID = "10000000000000001"
HOST = "192.0.2.69"
FIRMWARE = "V0.11.2"
TOKEN = "test-permanent-token"
SESSION_TOKEN = "test-session-token"

# DeviceService/ListDevices, without a token
LIST_DEVICES = {'devices': [{'id': '10000000000000001',
              'name': 'xTool C1',
              'capability': {'device': {'id': '10000000000000001',
                                        'deviceCode': 'DQ003',
                                        'sn': 'MXTESTC10001',
                                        'deviceName': 'xTool C1'}}}],
 'total': 1,
 'limit': 10}

# Any other call without (or with an expired) session token: HTTP 401
UNAUTHENTICATED = {'code': 'unauthenticated', 'message': 'missing authorization header'}

# PairingService/Pair: with a stored token at once, without one after the button
PAIR_AUTHORIZED = {"authState": AUTH_AUTHORIZED, "token": TOKEN, "sessionToken": SESSION_TOKEN, "message": "authorized"}
PAIR_WAITING = {"authState": AUTH_WAITING_BUTTON, "message": "need button confirm; call WatchPairing"}
# PairingService/WatchPairing while it waits for the button
WATCH_WAITING = {"authState": AUTH_WAITING_BUTTON, "message": "waiting for button"}
WATCH_TIMEOUT = {"authState": "AUTH_STATE_TIMEOUT", "message": "button confirm timeout"}

# /sys/device/status/main@1 Get (asleep)
STATUS = {'desc': None,
 'error_capability': None,
 'error_code': None,
 'error_info': None,
 'error_message': None,
 'error_motion': None,
 'error_recoverable': None,
 'error_recovery': None,
 'error_severity': None,
 'error_source_id': None,
 'error_type': None,
 'error_vendor_code': None,
 'idle_enter_category': None,
 'idle_enter_error_code': None,
 'idle_enter_from_state': None,
 'idle_enter_initial_reason': None,
 'idle_enter_initial_state': None,
 'idle_enter_reason': None,
 'job_id': '',
 'last_scan': {'artifact_uri': 'artifact:250cdee5-8a11-4620-94f0-a5cd891dd9e1',
               'dpi': 600,
               'height': 8000,
               'width': 7776},
 'material_loaded': False,
 'mode': 'sleep',
 'online': None,
 'pause_reason': None,
 'process_type': 'print',
 'progress': 1,
 'roll_pending_cut': False,
 'sub_mode': ''}

# /sys/device/summary/main@1 Get (its calibration and configs left out)
SUMMARY = {'firmware': {'package_version': 'V0.11.2'},
 'identity': {'device_name': 'xTool C1',
              'machine_type': 'DQ003',
              'sn': 'MXTESTC10001',
              'uuid': 'test-uuid'},
 'ink_status': {'inkjet_type': 1,
                'lot_id': 'test-lot_id',
                'remaining': {'c': {'ml': 7.588743359047618, 'pct': 99.6022565875},
                              'k': {'ml': 6.697406297904762, 'pct': 99.04614947605634},
                              'm': {'ml': 7.301139553333333, 'pct': 99.56099390909091},
                              'y': {'ml': 6.636412002666667, 'pct': 99.54618004}},
                'supplier': 1},
 'machine_state': {'mode': 'sleep', 'sub_mode': ''},
 'network': {'connection_type': 'wlan', 'ip': '192.0.2.69'},
 'work_heads': {'slot_a': {'type': 1}, 'slot_b': {'type': 21}},
 'working_statistics': {'job_count': 5,
                        'last_work_duration_seconds': 34,
                        'standby_time_seconds': 192405,
                        'working_time_seconds': 279}}

# /dev/sensor/lid/main@1 GetState
LID = {'closed': True, 'timestamp': 1795895722799}

# /core/device/toolhead@1 GetStatus
TOOLHEADS = {'monitor_running': True,
 'slots': [{'category': 'inkjet',
            'installed': True,
            'slot_id': 'A',
            'type': 1,
            'type_name': 'inkjet'},
           {'category': 'blade',
            'installed': True,
            'slot_id': 'B',
            'type': 21,
            'type_name': 'fine_cut_knife'}]}

# /dev/net/wlan/main@1 GetStatus
WLAN = {'bssid': '02:00:00:00:00:01',
 'channel': 44,
 'frequency_mhz': 5220,
 'ip_address': '192.0.2.69',
 'is_active': True,
 'signal': -61,
 'ssid': 'TestNet',
 'target_ssid': ''}

# EventService/SubscribeEvents: the status after the button press
STATUS_SNAPSHOT_EVENT = {'eventId': '6977c549-b7c8-4376-96d7-a43fcccfb3b4',
 'topic': 'device.status@1.snapshot',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'device.status@1',
                         'capabilityId': '/sys/device/status/main@1'}},
 'ts': '2026-11-28T19:53:56.130113369Z',
 'seq': '54366',
 'trait': {'traitId': 'device.status@1',
           'eventName': 'snapshot',
           'deviceId': '10000000000000001',
           'payload': {'desc': None,
                       'error_capability': None,
                       'error_code': None,
                       'error_info': None,
                       'error_message': None,
                       'error_motion': None,
                       'error_recoverable': None,
                       'error_recovery': None,
                       'error_severity': None,
                       'error_source_id': None,
                       'error_type': None,
                       'error_vendor_code': None,
                       'idle_enter_category': 'unknown',
                       'idle_enter_error_code': None,
                       'idle_enter_from_state': 'connect_pending',
                       'idle_enter_initial_reason': 'net_connect_key',
                       'idle_enter_initial_state': 'connect_pending',
                       'idle_enter_reason': 'net_connect_key',
                       'job_id': '',
                       'last_scan': {'artifact_uri': 'artifact:250cdee5-8a11-4620-94f0-a5cd891dd9e1',
                                     'dpi': 600,
                                     'height': 8000,
                                     'width': 7776},
                       'material_loaded': False,
                       'mode': 'idle',
                       'online': None,
                       'pause_reason': None,
                       'process_type': 'print',
                       'progress': 1,
                       'roll_pending_cut': False,
                       'sub_mode': 'unloaded'}}}

# ... the mode change that came with it
MODE_CHANGED_EVENT = {'eventId': '39b36983-6002-4296-a7c3-dde205f51bde',
 'topic': 'device.status@1.mode_changed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'device.status@1',
                         'capabilityId': '/sys/device/status/main@1'}},
 'ts': '2026-11-28T19:53:56.130814715Z',
 'seq': '54367',
 'trait': {'traitId': 'device.status@1',
           'eventName': 'mode_changed',
           'deviceId': '10000000000000001',
           'payload': {'current_mode': 'idle',
                       'current_sub_mode': 'unloaded',
                       'previous_mode': 'idle',
                       'previous_sub_mode': 'net_connect_waiting',
                       'reason': 'net_connect_key'}}}

# ... the lid closed
LID_CLOSED_EVENT = {'eventId': '13d860c1-4991-46cb-896d-0caed268761d',
 'topic': 'sensor.lid@1.LidClosed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'sensor.lid@1',
                         'capabilityId': '/dev/sensor/lid/main@1'}},
 'ts': '2026-11-28T19:54:04.528054466Z',
 'seq': '54386',
 'trait': {'traitId': 'sensor.lid@1',
           'eventName': 'LidClosed',
           'deviceId': '10000000000000001',
           'payload': {'closed': True, 'instance': '/dev/sensor/lid/main@1'}}}

# ... a short press of the button
BUTTON_EVENT = {'eventId': '1f850bba-dd94-4bd1-9ac3-8aad2504abe5',
 'topic': 'input.button@1.Pressed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'input.button@1',
                         'capabilityId': '/dev/button/main@1'}},
 'ts': '2026-11-28T19:53:55.968457188Z',
 'seq': '54361',
 'trait': {'traitId': 'input.button@1',
           'eventName': 'Pressed',
           'deviceId': '10000000000000001',
           'payload': {'type': 'short'}}}

# ... the lid opened
LID_OPENED_EVENT = {'eventId': 'ba383840-3872-4215-8553-ea86272ab15c',
 'topic': 'sensor.lid@1.LidOpened',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'sensor.lid@1',
                         'capabilityId': '/dev/sensor/lid/main@1'}},
 'ts': '2026-11-28T20:50:49.640146126Z',
 'seq': '55899',
 'trait': {'traitId': 'sensor.lid@1',
           'eventName': 'LidOpened',
           'deviceId': '10000000000000001',
           'payload': {'closed': False, 'instance': '/dev/sensor/lid/main@1'}}}

# ... a double click of the button
DOUBLE_CLICK_EVENT = {'eventId': '6366843c-39fa-411d-99ea-b80bffc84082',
 'topic': 'input.button@1.DoubleClicked',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'input.button@1',
                         'capabilityId': '/dev/button/main@1'}},
 'ts': '2026-11-28T20:51:07.784820447Z',
 'seq': '56044',
 'trait': {'traitId': 'input.button@1',
           'eventName': 'DoubleClicked',
           'deviceId': '10000000000000001',
           'payload': {}}}

# ... the button held for 3 s
LONG_PRESS_EVENT = {'eventId': '08e54ecb-5337-41c0-ae4c-c371c9e8093d',
 'topic': 'input.button@1.LongPressed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'input.button@1',
                         'capabilityId': '/dev/button/main@1'}},
 'ts': '2026-11-28T21:21:12.617423654Z',
 'seq': '57334',
 'trait': {'traitId': 'input.button@1',
           'eventName': 'LongPressed',
           'deviceId': '10000000000000001',
           'payload': {}}}

# ... material placed: the C1 feeds and scans it (no job)
FEED_STARTED_EVENT = {'eventId': '33cf5ee4-646e-4282-bea9-e1fe592c9b20',
 'topic': 'device.status@1.mode_changed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'device.status@1',
                         'capabilityId': '/sys/device/status/main@1'}},
 'ts': '2026-11-28T20:51:24.977355750Z',
 'seq': '56066',
 'trait': {'traitId': 'device.status@1',
           'eventName': 'mode_changed',
           'deviceId': '10000000000000001',
           'payload': {'current_mode': 'running',
                       'current_sub_mode': 'feeding',
                       'previous_mode': 'idle',
                       'previous_sub_mode': 'unloaded',
                       'reason': 'feed_start'}}}

# ... a setting changed (scan precision set to 600 DPI)
PREFERENCE_CHANGED_EVENT = {'eventId': '9ce6d3fc-ac81-4b13-9b27-20df69b6d784',
 'topic': 'sys.device.preferences@1.Changed',
 'source': {'resource': {'deviceId': '10000000000000001',
                         'traitId': 'sys.device.preferences@1',
                         'capabilityId': '/sys/preferences/main@1'}},
 'ts': '2026-11-28T20:50:49.640763304Z',
 'seq': '55900',
 'trait': {'traitId': 'sys.device.preferences@1',
           'eventName': 'Changed',
           'deviceId': '10000000000000001',
           'payload': {'changes': {'cis_dpi': 600}}}}

# /sys/preferences/main@1 Get (the calibration, axis and ink counts left out)
PREFERENCES = {'auto_feed': True,
 'auto_start': False,
 'cis_dpi': 300,
 'device_name': 'xTool C1',
 'ink_maintain_enabled': True,
 'ink_post_print_enabled': False,
 'ink_pre_print_enabled': True,
 'ink_scheduled_enabled': True,
 'ink_scheduled_interval_days': 1,
 'sleep_timeout': 1200}

# /sys/preferences/main@1 Set {key: value}
PREFERENCE_SET = {'success': True}

# JobServiceV2/ListJobs {limit: 1}: the newest job, a calibration Studio ran
LIST_JOBS = {'jobs': [{'jobId': 'a5f3eee2-7e3f-47e5-a34b-0ba52e4c00f3',
           'plan': {'recipeId': 'dq003-whole-machine-calibration',
                    'workflowId': 'dq003-whole-machine-calibration',
                    'materialProfileId': 'dq003-whole-machine-calibration',
                    'steps': [{'intent': 'print',
                               'mode': 'raster',
                               'traitId': 'process.inkjet@1',
                               'operation': 'Execute',
                               'params': {'processingType': 'INK_PRINT'},
                               'layerTags': ['whole_machine_calibration_print'],
                               'artifact': {'type': 'prn',
                                            'path': 'artifact:1fdd23b1-40c4-486a-9642-8807204ecb94',
                                            'metadata': {'_gcode_path': 'printer_gcode.txt',
                                                         'algorithmId': 'ink-print',
                                                         'groupKey': 'whole-machine-calibration',
                                                         'originalType': 'prn',
                                                         'taskKey': 'whole-machine-calibration:print'}}},
                              {'index': 1,
                               'intent': 'fine_cut',
                               'mode': 'vector',
                               'traitId': 'process.cutting@1',
                               'operation': 'Execute',
                               'params': {'processingType': 'DQ_FINE_CUT'},
                               'layerTags': ['whole_machine_calibration_cut'],
                               'artifact': {'type': 'gcode',
                                            'path': 'artifact:5b34aeba-4eaf-4bca-a60d-24fddd693615',
                                            'metadata': {'_gcode_path': 'artifact:5b34aeba-4eaf-4bca-a60d-24fddd693615',
                                                         'algorithmId': 'blade-gcode',
                                                         'groupKey': 'whole-machine-calibration',
                                                         'taskKey': 'whole-machine-calibration:fine_cut'}}}],
                    'resolvedParams': {'auto_start': True}},
           'workflowState': {'workflowId': 'dq003-whole-machine-calibration',
                             'currentStep': 1,
                             'totalSteps': 2,
                             'steps': [{'intent': 'print',
                                        'mode': 'raster',
                                        'status': 'STEP_SUCCEEDED',
                                        'progress': 1,
                                        'elapsedSec': 10},
                                       {'intent': 'fine_cut',
                                        'mode': 'vector',
                                        'status': 'STEP_SUCCEEDED',
                                        'progress': 1,
                                        'reason': 'executing motion',
                                        'elapsedSec': 7}],
                             'context': {'job_id': 'a5f3eee2-7e3f-47e5-a34b-0ba52e4c00f3'}},
           'status': 'JOB_SUCCEEDED',
           'progress': 1,
           'createdAt': '2026-11-26T19:58:36.565154118Z',
           'startedAt': '2026-11-26T19:58:36.907038536Z',
           'finishedAt': '2026-11-26T19:59:11.071005255Z',
           'firstRunningAt': '2026-11-26T19:58:36.907072037Z',
           'metadata': {'deviceId': 'MXTESTC10001',
                        'labels': {'runtime.snapshot_phase': 'submission',
                                   'runtime.versions': 'auto-process:V0.11.2+kernel:V01.00.36+schemas:V0.11.1',
                                   'runtime.versions.sampled_at': '2026-11-26T19:55:16.723457151Z'},
                        'origin': 'JOB_ORIGIN_UPPER_COMPUTER'},
           'planSource': 'PLAN_SOURCE_UPPER_COMPUTER'}],
 'total': 5}

# JobServiceV2/PauseJob for that finished job: HTTP 400
PAUSE_FINISHED_JOB = {'code': 'failed_precondition',
 'message': '[api] JOB_INVALID_STATE_TRANSITION: map[attempted_action:pause '
            'current_state:JOB_SUCCEEDED job_id:a5f3eee2-7e3f-47e5-a34b-0ba52e4c00f3]'}

# (capability, operation) -> result of OrchestratorService/InvokeSync
DIAGNOSTICS = json.loads(Path(__file__).with_name("c1_diagnostics_capture.json").read_text())
CAPABILITIES: dict[tuple[str, str], Any] = {
    ("/sys/device/status/main@1", "Get"): STATUS,
    ("/sys/device/summary/main@1", "Get"): SUMMARY,
    ("/dev/sensor/lid/main@1", "GetState"): LID,
    ("/core/device/toolhead@1", "GetStatus"): TOOLHEADS,
    ("/dev/net/wlan/main@1", "GetStatus"): WLAN,
    ("/sys/preferences/main@1", "Get"): PREFERENCES,
    ("/dev/sensor/mat_presence/main@1", "GetStatus"): DIAGNOSTICS["mat"],
    ("/dev/printing/head/slot_1@1", "GetStatus"): DIAGNOSTICS["head"],
    ("/dev/printing/head/slot_1@1", "GetInkjetType"): DIAGNOSTICS["type"],
}


class FakeC1(UcpProtocol):
    """A C1 that answers from the captured replies and records what it was sent."""

    def __init__(self, host: str, *args: Any, **kwargs: Any) -> None:
        super().__init__(host, *args, **kwargs)
        self.sent: list[tuple[str, dict[str, Any]]] = []
        # What Pair answers, in turn (the last one stays)
        self.pair_replies: list[dict[str, Any]] = [PAIR_AUTHORIZED]
        self.watch_events: list[dict[str, Any]] = []
        self.stream_events: list[dict[str, Any]] = []
        self.capabilities = copy.deepcopy(CAPABILITIES)
        # What ListJobs answers: its newest job
        self.jobs = copy.deepcopy(LIST_JOBS)
        # Refuse the next authorized calls as if the session token expired
        self.refuse_session = 0

    def set_job(self, status: str, job_id: str = "a5f3eee2-7e3f-47e5-a34b-0ba52e4c00f3") -> None:
        """The newest job as another state (the captured job, changed), and the mode that goes with it."""
        job = self.jobs["jobs"][0]
        job["jobId"], job["status"] = job_id, status
        mode = {"JOB_QUEUED": "job_ready", "JOB_RUNNING": "working", "JOB_PAUSED": "paused"}.get(status, "idle")
        self.capabilities[("/sys/device/status/main@1", "Get")] = {**STATUS, "mode": mode, "sub_mode": ""}

    async def _post(self, path: str, body: dict[str, Any], auth: bool = True, timeout: float = 10.0):
        self.sent.append((path, body))
        if path == UCP_LIST_DEVICES:
            return 200, LIST_DEVICES
        if path == UCP_PAIR:
            return 200, self.pair_replies.pop(0) if len(self.pair_replies) > 1 else self.pair_replies[0]
        if not auth or not self._session_token or self.refuse_session:
            self.refuse_session = max(0, self.refuse_session - 1)
            return 401, UNAUTHENTICATED
        if path == UCP_LIST_JOBS:
            reply = copy.deepcopy(self.jobs)
            if "status" in body:
                reply["jobs"] = [job for job in reply["jobs"] if job["status"] == body["status"]]
                reply["total"] = len(reply["jobs"])
            return 200, reply
        if path in UCP_JOB_CONTROL.values():
            job = self.jobs["jobs"][0]
            action = next(action for action, method in UCP_JOB_CONTROL.items() if method == path)
            allowed = {"pause": ("JOB_RUNNING",), "resume": ("JOB_PAUSED",)}.get(
                action, ("JOB_QUEUED", "JOB_RUNNING", "JOB_PAUSED"))
            if body.get("jobId") != job["jobId"] or job["status"] not in allowed:
                return 400, PAUSE_FINISHED_JOB
            self.set_job({"pause": "JOB_PAUSED", "resume": "JOB_RUNNING", "cancel": "JOB_CANCELED"}[action], job["jobId"])
            return 200, copy.deepcopy(job)
        if path == UCP_INVOKE and body["operation"] == "Set" and body["capabilityId"] == "/sys/preferences/main@1":
            self.capabilities[("/sys/preferences/main@1", "Get")].update(body["params"])
            return 200, {"jobId": "test", "state": "SUCCEEDED", "result": PREFERENCE_SET}
        if path == UCP_INVOKE:
            result = self.capabilities.get((body["capabilityId"], body["operation"]))
            if result is None:
                return 200, {"jobId": "test", "state": "FAILED", "error": "not captured"}
            return 200, {"jobId": "test", "state": "SUCCEEDED", "result": result}
        return 404, {"code": "unimplemented", "message": path}

    async def _stream(self, path: str, body: dict[str, Any], headers: dict[str, str], timeout: float | None):
        self.sent.append((path, body))
        for message in self.watch_events if path == UCP_WATCH_PAIRING else self.stream_events:
            yield message
        if path == UCP_SUBSCRIBE:
            # The device keeps the event stream open
            await asyncio.Event().wait()
