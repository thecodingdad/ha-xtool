"""Security regressions for the C1 UCP transport."""

from __future__ import annotations

import asyncio
import json
import ssl
import struct
from unittest.mock import AsyncMock

import pytest

from custom_components.xtool.protocols.base import PairingRequired
from custom_components.xtool.protocols.ucp.protocol import UCP_INVOKE, UcpError, UcpProtocol, UcpUnauthorized, _decode_connect_frames
from tests.models.c1_capture import HOST, LIST_DEVICES, SERIAL, TOKEN, FakeC1


class _Response:
    def __init__(self, status: int, body: str = "{}", chunks: tuple[bytes, ...] = ()) -> None:
        self.status = status
        self._body = body
        self._chunks = chunks
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def text(self) -> str:
        return self._body

    async def iter_any(self):
        for chunk in self._chunks:
            yield chunk


class _Session:
    closed = False

    def __init__(self, response: _Response) -> None:
        self.response = response
        self.request: tuple[str, dict] | None = None

    def post(self, url: str, **kwargs):
        self.request = (url, kwargs)
        return self.response


async def test_cached_token_without_trusted_serial_does_no_network() -> None:
    protocol = FakeC1(HOST)
    protocol.pairing_token = TOKEN
    with pytest.raises(PairingRequired):
        await protocol.connect()
    assert protocol.sent == []


def test_authorization_rejects_non_string_credentials() -> None:
    protocol = FakeC1(HOST, expected_serial_number=SERIAL)
    with pytest.raises(PairingRequired):
        protocol._authorized({
            "authState": "AUTH_STATE_TOKEN_AUTHORIZED",
            "token": 3,
            "sessionToken": True,
        })
    assert protocol._session_token == ""


@pytest.mark.parametrize("message", [[], "authorized", 1, None])
def test_stream_decoder_rejects_non_object_messages(message) -> None:
    payload = json.dumps(message).encode()
    with pytest.raises(ValueError, match="JSON object"):
        _decode_connect_frames([struct.pack(">BI", 0, len(payload)) + payload])


def test_stream_decoder_rejects_truncated_frames() -> None:
    with pytest.raises(ValueError, match="truncated"):
        _decode_connect_frames([b"\x00\x00\x00"])


def test_stream_decoder_rejects_oversized_frames() -> None:
    with pytest.raises(ValueError, match="4 MiB"):
        _decode_connect_frames([struct.pack(">BI", 0, 4 * 1024 * 1024 + 1)])


def test_stream_decoder_preserves_data_flags_and_empty_end_metadata() -> None:
    payload = b'{"value":1}'
    frames = [
        struct.pack(">BI", 0, len(payload)) + payload,
        b"\x02\x00\x00\x00\x00",
    ]
    decoded = _decode_connect_frames([frames[0][:3], frames[0][3:] + frames[1]])
    assert decoded == [(0, {"value": 1}), (2, {})]


def test_stream_decoder_rejects_unknown_flags() -> None:
    with pytest.raises(ValueError, match="flags"):
        _decode_connect_frames([b"\x01\x00\x00\x00\x00"])


def test_ucp_rejects_unsafe_identity_for_certificate_hostname() -> None:
    with pytest.raises(ValueError, match="TLS hostname"):
        UcpProtocol(HOST, expected_serial_number="SN/name", verify_device_certificate=True)


async def test_identity_selection_does_not_adopt_a_different_cached_identity() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    other = {"devices": [{
        **LIST_DEVICES["devices"][0],
        "capability": {"device": {"deviceCode": "DQ003", "sn": "OTHER123"}},
    }]}
    protocol._post = AsyncMock(return_value=(200, other))
    with pytest.raises(ConnectionError, match="trusted C1 identity"):
        await protocol._identify()
    assert protocol._device_id == ""


async def test_authenticated_transport_requires_bound_identity_before_session() -> None:
    protocol = UcpProtocol(HOST)
    protocol._post = AsyncMock()
    with pytest.raises(PairingRequired):
        await protocol._call("/ucp.v1.OrchestratorService/InvokeSync", {})
    protocol._post.assert_not_awaited()


def test_credential_echoes_are_redacted_before_errors_are_logged() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = "permanent-secret"
    protocol._session_token = "session-secret"
    assert protocol._redact_credentials("permanent-secret/session-secret") == "[redacted]/[redacted]"


async def test_failed_invoke_reply_redacts_credentials_in_exception() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = "permanent-secret"
    protocol._session_token = "session-secret"
    protocol._call = AsyncMock(return_value={
        "state": "FAILED",
        "error": "permanent-secret session-secret",
    })
    with pytest.raises(UcpError) as caught:
        await protocol.invoke("/secret", "Get")
    assert "[redacted] [redacted]" in str(caught.value)
    assert "permanent-secret" not in str(caught.value)
    assert "session-secret" not in str(caught.value)


@pytest.mark.parametrize("status", [401, 403])
async def test_second_unauthorized_response_preserves_api_exception(status) -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    protocol.pairing_token = TOKEN
    protocol._session_token = "old-session"
    protocol._post = AsyncMock(side_effect=[
        (401, {"message": "expired"}),
        (status, {"message": "still expired"}),
    ])
    protocol._authorize = AsyncMock()
    with pytest.raises(UcpUnauthorized):
        await protocol._call(UCP_INVOKE, {})
    assert protocol._post.await_count == 2
    protocol._authorize.assert_awaited_once()


async def test_concurrent_expired_session_calls_share_one_renewal() -> None:
    class ConcurrentExpiry(FakeC1):
        def __init__(self):
            super().__init__(HOST, expected_serial_number=SERIAL)
            self.pairing_token = TOKEN
            self._session_token = "expired-session"
            self.expired_requests = 0
            self.expiry_barrier = asyncio.Event()
            self.pair_calls = 0

        async def _post(self, path, body, auth=True, timeout=10.0):
            if path == UCP_INVOKE:
                if self.expired_requests < 3:
                    self.expired_requests += 1
                    if self.expired_requests == 3:
                        self.expiry_barrier.set()
                    await self.expiry_barrier.wait()
                    return 401, {"code": "unauthenticated", "message": "expired"}
                return 200, {"state": "SUCCEEDED", "result": {}}
            if path.endswith("/Pair"):
                self.pair_calls += 1
                await asyncio.sleep(0)
                return 200, {
                    "authState": "AUTH_STATE_TOKEN_AUTHORIZED",
                    "token": TOKEN,
                    "sessionToken": f"new-session-{self.pair_calls}",
                }
            raise AssertionError(path)

    protocol = ConcurrentExpiry()
    await asyncio.gather(*(protocol._call(UCP_INVOKE, {}) for _ in range(3)))
    assert protocol.pair_calls == 1


async def test_https_request_uses_verified_expected_serial_hostname() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL, verify_device_certificate=True)
    session = _Session(_Response(200))
    protocol._session = session
    await protocol._post("/ucp.v1.DeviceService/ListDevices", {}, auth=False)
    assert session.request is not None
    _, kwargs = session.request
    assert kwargs["allow_redirects"] is False
    assert kwargs["server_hostname"] == f"{SERIAL.lower()}.xtooldevice.com"
    assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert kwargs["ssl"].check_hostname is True


async def test_initial_identity_probe_is_anonymous_before_serial_is_known() -> None:
    protocol = UcpProtocol(HOST, verify_device_certificate=True)
    session = _Session(_Response(200))
    protocol._session = session
    await protocol._post("/ucp.v1.DeviceService/ListDevices", {}, auth=False)
    assert session.request is not None
    kwargs = session.request[1]
    assert "server_hostname" not in kwargs
    assert kwargs["ssl"].verify_mode == ssl.CERT_NONE


async def test_unverified_https_does_not_use_serial_as_sni() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    session = _Session(_Response(200))
    protocol._session = session
    await protocol._post("/ucp.v1.DeviceService/ListDevices", {}, auth=False)
    assert session.request is not None
    _, kwargs = session.request
    assert "server_hostname" not in kwargs
    assert kwargs["ssl"].verify_mode == ssl.CERT_NONE
    assert kwargs["ssl"].check_hostname is False


def test_unverified_mode_accepts_serial_not_safe_for_tls_hostname() -> None:
    UcpProtocol(HOST, expected_serial_number="SN/name")


@pytest.mark.parametrize("devices", [
    [{"capability": True}],
    [{"capability": {"device": []}}],
    [{"capability": {"device": {"deviceCode": "DQ003", "sn": SERIAL}}}],
])
async def test_identify_skips_malformed_rows_and_selects_first_valid(devices) -> None:
    protocol = UcpProtocol(HOST)
    protocol._post = AsyncMock(return_value=(200, {"devices": devices + [
        {"id": "first", "capability": {"device": {"deviceCode": "DQ003", "sn": SERIAL}}},
        {"id": "second", "capability": {"device": {"deviceCode": "DQ003", "sn": "OTHER123"}}},
    ]}))
    await protocol._identify()
    assert protocol._device_id == "first"
    assert protocol.expected_serial_number == SERIAL


async def test_identify_matches_stored_serial_among_multiple_rows() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    protocol._post = AsyncMock(return_value=(200, {"devices": [
        {"id": "other", "capability": {"device": {"deviceCode": "DQ003", "sn": "OTHER123"}}},
        {"id": "match", "capability": {"device": {"deviceCode": "DQ003", "sn": SERIAL}}},
        {"id": "duplicate", "capability": {"device": {"deviceCode": "DQ003", "sn": SERIAL}}},
    ]}))
    await protocol._identify()
    assert protocol._device_id == "match"


async def test_http_redirect_is_rejected_at_transport_boundary() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    session = _Session(_Response(302, "credential-bearing redirect"))
    protocol._session = session
    with pytest.raises(UcpError, match="redirects are not allowed"):
        await protocol._post("/ucp.v1.PairingService/Pair", {"token": TOKEN}, auth=False)
    assert session.request is not None
    assert session.request[1]["allow_redirects"] is False


async def test_end_stream_metadata_cannot_authorize_pairing() -> None:
    metadata = json.dumps({"authState": "AUTH_STATE_TOKEN_AUTHORIZED", "token": "permanent", "sessionToken": "session"}).encode()
    frame = struct.pack(">BI", 2, len(metadata)) + metadata
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL)
    session = _Session(_Response(200, chunks=(frame,)))
    protocol._session = session
    events = [event async for event in protocol._stream(
        "/ucp.v1.PairingService/WatchPairing", {}, {}, 1,
    )]
    assert events == []
    assert protocol._session_token == ""
    assert session.request is not None
    assert "server_hostname" not in session.request[1]
    assert session.request[1]["ssl"].verify_mode == ssl.CERT_NONE


async def test_verified_stream_uses_serial_hostname_and_ca_validation() -> None:
    protocol = UcpProtocol(HOST, expected_serial_number=SERIAL, verify_device_certificate=True)
    protocol.pairing_token = TOKEN
    protocol._session_token = "session"
    session = _Session(_Response(200))
    protocol._session = session
    events = [event async for event in protocol._stream(
        "/ucp.v1.PairingService/WatchPairing", {}, {}, 1,
    )]
    assert events == []
    assert session.request is not None
    kwargs = session.request[1]
    assert kwargs["server_hostname"] == f"{SERIAL.lower()}.xtooldevice.com"
    assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
    assert kwargs["ssl"].check_hostname is True
