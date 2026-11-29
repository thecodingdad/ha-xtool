"""Real C1 job records plus explicitly synthetic ListJobs routing cases.

The retained hardware responses are GetDevice/GetJob subsets, not a capture of
PR #92's higher-level status reader or its controls. Routing the GetJob subsets
through ListJobs is a test adapter; no live ListJobs envelope was retained.
"""

from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import AsyncMock

from custom_components.xtool.protocols.ucp.protocol import UCP_LIST_JOBS, UcpProtocol

CAPTURE = json.loads(Path(__file__).with_name('c1_real_job_capture.json').read_text())


async def test_operator_run_print_cut_records_produce_started_and_finished_events():
    protocol = UcpProtocol('192.0.2.10')
    current = CAPTURE['cases'][0]['get_job']

    async def reply(path, payload):
        assert path == UCP_LIST_JOBS
        if payload.get('status') not in (None, current['status']):
            return {}
        return {'jobs': [deepcopy(current)]}

    protocol._call = AsyncMock(side_effect=reply)
    events = []
    for case in CAPTURE['cases']:
        current = case['get_job']
        assert case['get_device']['status'] == 'DEVICE_STATUS_IDLE'
        await protocol._look_at_jobs()
        events.extend(protocol.pending_job_events)
        protocol.pending_job_events.clear()
    assert events == ['started', 'finished']
    assert CAPTURE['operator_reported_sequence'] == ['print', 'cut']
    assert CAPTURE['ha_state_sequence'] == ['idle', 'processing', 'idle']


async def test_current_running_job_is_preferred_to_newer_queued_history():
    """Synthetic list routing; the running record itself is a hardware subset."""
    protocol = UcpProtocol('192.0.2.10')
    running = deepcopy(CAPTURE['cases'][1]['get_job'])
    queued = {'jobId': 'SYNTHETIC_NEWER_QUEUED', 'status': 'JOB_QUEUED'}
    calls = []

    async def reply(path, payload):
        assert path == UCP_LIST_JOBS
        calls.append(payload)
        if payload.get('status') == 'JOB_RUNNING':
            return {'jobs': [running]}
        if payload.get('status') == 'JOB_PAUSED':
            return {}
        return {'jobs': [queued]}

    protocol._call = AsyncMock(side_effect=reply)
    assert (await protocol._newest_job())['jobId'] == running['jobId']
    assert calls[0]['status'] == 'JOB_RUNNING'


async def test_paused_job_is_preferred_when_running_filter_is_empty():
    """Paused is a synthetic state; it has not been hardware-observed."""
    protocol = UcpProtocol('192.0.2.10')
    paused = {'jobId': 'SYNTHETIC_PAUSED', 'status': 'JOB_PAUSED'}

    async def reply(path, payload):
        assert path == UCP_LIST_JOBS
        if payload.get('status') == 'JOB_RUNNING':
            return {}
        if payload.get('status') == 'JOB_PAUSED':
            return {'jobs': [paused]}
        return {'jobs': [{'jobId': 'SYNTHETIC_QUEUED', 'status': 'JOB_QUEUED'}]}

    protocol._call = AsyncMock(side_effect=reply)
    assert (await protocol._newest_job()) == paused
