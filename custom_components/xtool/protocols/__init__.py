"""xTool protocol families and device registry."""

from __future__ import annotations

import logging

from ..discovery import DiscoveredDevice, identify_host
from .base import (
    ConnectionInfo,
    DeviceInfo,
    LaserInfo,
    XtoolDeviceModel,
    XtoolDeviceState,
    XtoolProtocol,
)
from .d_series import (
    DSeriesProtocol,
    XTOOL_D1,
    XTOOL_D1_PRO,
    XTOOL_D1_PRO_2_0,
)
from .rest import (
    RestProtocol,
    XTOOL_APPAREL_PRINTER,
    XTOOL_APPAREL_PRINTER_PLUS,
    XTOOL_F1,
    XTOOL_F1_ULTRA,
    XTOOL_F1_ULTRA_V2,
    XTOOL_F2,
    XTOOL_F2_ULTRA,
    XTOOL_F2_ULTRA_SINGLE,
    XTOOL_F2_ULTRA_UV,
    XTOOL_GS005,
    XTOOL_M1,
    XTOOL_M1_ULTRA,
    XTOOL_METALFAB,
    XTOOL_P1,
    XTOOL_P2,
    XTOOL_P2S,
    XTOOL_P3,
)
from .s1 import S1Protocol, XTOOL_S1
from .ucp import UcpProtocol, XTOOL_C1
from .ws_v2 import (
    WSV2_MODELS,
    WSV2PairingFailed,
    WSV2PairingRequired,
    WSV2Protocol,
)

_LOGGER = logging.getLogger(__name__)


def _normalize(text: str) -> str:
    # Newer firmware announces names with underscores ("xTool_F1_Ultra").
    return text.upper().replace(" ", "").replace("-", "").replace("_", "")


def _registry_key(model: XtoolDeviceModel) -> str:
    """Composite key so V1/V2 siblings of one model_id don't collide."""
    return f"{model.model_id}_{model.protocol_version}"


_ALL_MODELS: tuple[XtoolDeviceModel, ...] = (
    XTOOL_S1,
    XTOOL_D1, XTOOL_D1_PRO, XTOOL_D1_PRO_2_0,
    XTOOL_F1, XTOOL_F1_ULTRA, XTOOL_F1_ULTRA_V2, XTOOL_GS005,
    XTOOL_F2, XTOOL_F2_ULTRA, XTOOL_F2_ULTRA_SINGLE, XTOOL_F2_ULTRA_UV,
    XTOOL_M1, XTOOL_M1_ULTRA, XTOOL_METALFAB,
    XTOOL_P1, XTOOL_P2, XTOOL_P2S, XTOOL_P3,
    XTOOL_APPAREL_PRINTER, XTOOL_APPAREL_PRINTER_PLUS,
    *WSV2_MODELS,
    XTOOL_C1,
)


DEVICE_MODELS: dict[str, XtoolDeviceModel] = {
    _registry_key(m): m for m in _ALL_MODELS
}


def detect_models(device_name: str) -> list[XtoolDeviceModel]:
    """All registered models whose discovery_match (or model_id) appears in
    the discovered name. Sorted by match length descending so longer
    matches rank first within each protocol_version. Returns ``[]`` on
    no match.
    """
    name_norm = _normalize(device_name)
    hits: list[tuple[int, XtoolDeviceModel]] = []
    for model in _ALL_MODELS:
        patterns = model.discovery_match or (model.model_id,)
        for pattern in patterns:
            if not pattern:
                continue
            if _normalize(pattern) in name_norm:
                hits.append((len(_normalize(pattern)), model))
                break
    hits.sort(key=lambda h: h[0], reverse=True)
    return [model for _, model in hits]


def detect_model(device_name: str) -> XtoolDeviceModel:
    """Backwards-compat: first V1 candidate, else first candidate, else
    placeholder. Used by the options flow's "is this an S1?" check —
    callers that need V1/V2 disambiguation should use ``detect_models``.
    """
    candidates = detect_models(device_name)
    if not candidates:
        return XtoolDeviceModel(model_id="unknown", name=device_name)
    for model in candidates:
        if model.protocol_version == "V1":
            return model
    return candidates[0]


# Granular failure reasons surfaced by ``validate_connection``. Each is
# also a translation key in ``translations/en.json`` (``error`` + ``abort``
# blocks) so the config flow can render a precise hint.
VALIDATION_ERROR_UDP_NO_REPLY = "udp_no_reply"
VALIDATION_ERROR_UNKNOWN_MODEL = "unknown_model"
VALIDATION_ERROR_PROTOCOL_FAILED = "protocol_failed"
VALIDATION_ERROR_PAIRING_REQUIRED = "pairing_required"
VALIDATION_ERROR_PAIRING_TIMEOUT = "pairing_timeout"
VALIDATION_ERROR_PAIRING_BLOCKED = "pairing_blocked"


async def _connect_for_validation(
    protocol: XtoolProtocol, pairing_token: str, pairing_timeout: float | None,
) -> None:
    """Connect; WS-V2 and UCP present the stored token and, when
    ``pairing_timeout`` is set, wait that long for a button press if the
    device asks for one."""
    if isinstance(protocol, (WSV2Protocol, UcpProtocol)):
        protocol.pairing_token = pairing_token
        if pairing_timeout is not None:
            await protocol.pair(pairing_timeout)
            return
    await protocol.connect()


def _pairing_error(err: Exception) -> str | None:
    if isinstance(err, WSV2PairingRequired):
        return VALIDATION_ERROR_PAIRING_REQUIRED
    if isinstance(err, WSV2PairingFailed):
        if err.reason == "blocked":
            return VALIDATION_ERROR_PAIRING_BLOCKED
        return VALIDATION_ERROR_PAIRING_TIMEOUT
    return None


async def _identify_ucp(host: str) -> DiscoveredDevice | None:
    """Name a device that answers UCP (Connect-RPC on port 23333)."""
    device = await UcpProtocol(host).identify()
    if not device or not device.get("name"):
        return None
    sn = (((device.get("capability") or {}).get("device") or {}).get("sn")) or ""
    return DiscoveredDevice(
        ip=host,
        name=str(device["name"]),
        version=str(device.get("firmwareVersion", "")),
        protocol_version="UCP",
        serial_number=str(sn),
    )


async def validate_connection(
    host: str, pairing_token: str = "", pairing_timeout: float | None = None,
) -> ConnectionInfo | str:
    """Identify a device by UDP probe, then validate via its protocol.

    Selection algorithm:

    1. UDP discovery → device name.
    2. ``candidates = detect_models(name)``  (1..N entries)
    3. Pick the protocol the discovery reply came in, as Studio's
       discover worker does: the encrypted reply means V2, the legacy
       one V1. A model with only one protocol takes that one.
    4. Connect with that candidate's protocol_class and confirm.

    Returns a populated :class:`ConnectionInfo` on success or one of the
    ``VALIDATION_ERROR_*`` translation keys when the flow should be
    aborted with a precise hint to the user.
    """
    discovered = await identify_host(host)
    if discovered is None or not discovered.name:
        # UCP devices (C1) answer no UDP probe on a unicast address.
        discovered = await _identify_ucp(host) or discovered
    if discovered is None or not discovered.name:
        _LOGGER.debug("No UDP reply from %s — cannot identify device", host)
        return VALIDATION_ERROR_UDP_NO_REPLY

    candidates = detect_models(discovered.name)
    if not candidates:
        _LOGGER.warning(
            "Unrecognised xTool device %r at %s — no matching model",
            discovered.name, host,
        )
        return VALIDATION_ERROR_UNKNOWN_MODEL

    v1_candidate = next(
        (m for m in candidates if m.protocol_version == "V1"), None
    )
    v2_candidate = next(
        (m for m in candidates if m.protocol_version == "V2"), None
    )

    # When a laser answers both, discovery keeps the V2 reply. No probe
    # of port 28900: a V1 firmware can answer it too (F1 40.51.013, #91).
    if discovered.protocol_version == "V2":
        chosen = v2_candidate or v1_candidate
    else:
        chosen = v1_candidate or v2_candidate
    # A model on another protocol line (UCP) answers discovery like a V2
    # laser but talks only its own protocol.
    chosen = chosen or candidates[0]
    if chosen is not None:
        _LOGGER.info(
            "xTool %s at %s answered the %s discovery — using %s",
            chosen.model_id, host, discovered.protocol_version, chosen.protocol_version,
        )

    if chosen is None or chosen.protocol_class is None:
        _LOGGER.warning(
            "No usable protocol for xTool device %r at %s",
            discovered.name, host,
        )
        return VALIDATION_ERROR_UNKNOWN_MODEL

    protocol = chosen.protocol_class(host)
    try:
        await _connect_for_validation(protocol, pairing_token, pairing_timeout)
        info = await protocol.get_device_info()
        version = await protocol.get_version()
        firmware = info.main_firmware or version or ""
        # Same proof-of-life guard as ``validate_with_model``. Discovery
        # already filtered the address by name, but a V1-firmware
        # response with all-empty fields still indicates a bad pick.
        if not (
            info.serial_number
            or info.mac_address
            or info.device_name
            or firmware
        ):
            _LOGGER.warning(
                "Validation against %s as %s rejected: REST device-info "
                "endpoints returned no usable identity (tried "
                "/device/machineInfo, /v1/device/machineInfo, and the "
                "M1-shape /system + /getmachinetype stitch). Please open "
                "an issue at https://github.com/thecodingdad/ha-xtool/issues "
                "with this log line and the surrounding DEBUG output.",
                host, chosen.model_id,
            )
            return VALIDATION_ERROR_PROTOCOL_FAILED
        return ConnectionInfo(
            host=host,
            name=info.device_name or chosen.name,
            serial_number=info.serial_number,
            firmware_version=firmware,
            laser_power_watts=info.laser_power_watts,
            device_info=info,
            protocol_version=chosen.protocol_version,
            model_id=chosen.model_id,
            pairing_token=getattr(protocol, "pairing_token", ""),
        )
    except Exception as err:
        if (pairing_error := _pairing_error(err)) is not None:
            _LOGGER.info("Pairing with %s as %s: %s", host, chosen.model_id, err)
            return pairing_error
        _LOGGER.debug("Validation against %s as %s failed: %s",
                      host, chosen.model_id, err)
        return VALIDATION_ERROR_PROTOCOL_FAILED
    finally:
        await protocol.disconnect()


async def validate_with_model(
    host: str, model_id: str, protocol_version: str,
    pairing_token: str = "", pairing_timeout: float | None = None,
) -> ConnectionInfo | str:
    """Validate against an explicit model — bypasses UDP discovery.

    Used by the config flow's manual fallback when discovery cannot
    identify the device (firewall, multicast blocked, unknown model
    name). The user picks the right (model, protocol_version) pair
    via dropdown and we go straight to the protocol-level handshake.
    """
    composite_key = f"{model_id}_{protocol_version}"
    chosen = DEVICE_MODELS.get(composite_key)
    if chosen is None or chosen.protocol_class is None:
        _LOGGER.warning(
            "Unknown manual model selection: %s", composite_key,
        )
        return VALIDATION_ERROR_UNKNOWN_MODEL

    protocol = chosen.protocol_class(host)
    try:
        await _connect_for_validation(protocol, pairing_token, pairing_timeout)
        info = await protocol.get_device_info()
        version = await protocol.get_version()
        firmware = info.main_firmware or version or ""
        # Stateless protocols (RestProtocol) don't raise when the device
        # silently rejects every endpoint — the user could otherwise
        # pick the wrong (model, firmware) pair, get a config entry,
        # and watch every entity show as Unavailable. Require proof of
        # life: at least one identity field must come back populated.
        if not (
            info.serial_number
            or info.mac_address
            or info.device_name
            or firmware
        ):
            _LOGGER.debug(
                "Manual validation against %s as %s/%s rejected: "
                "device info is empty (likely wrong protocol_version)",
                host, chosen.model_id, chosen.protocol_version,
            )
            return VALIDATION_ERROR_PROTOCOL_FAILED
        return ConnectionInfo(
            host=host,
            name=info.device_name or chosen.name,
            serial_number=info.serial_number,
            firmware_version=firmware,
            laser_power_watts=info.laser_power_watts,
            device_info=info,
            protocol_version=chosen.protocol_version,
            model_id=chosen.model_id,
            pairing_token=getattr(protocol, "pairing_token", ""),
        )
    except Exception as err:
        if (pairing_error := _pairing_error(err)) is not None:
            _LOGGER.info("Pairing with %s as %s: %s", host, chosen.model_id, err)
            return pairing_error
        _LOGGER.debug(
            "Manual validation against %s as %s/%s failed: %s",
            host, chosen.model_id, chosen.protocol_version, err,
        )
        return VALIDATION_ERROR_PROTOCOL_FAILED
    finally:
        await protocol.disconnect()


def manual_model_options() -> dict[str, str]:
    """Return a ``{composite_key: label}`` mapping for the manual
    model dropdown.

    Models that exist in both V1 and V2 firmware lines get a
    ``(V1 firmware)`` / ``(V2 firmware)`` suffix so the user can pick
    the one matching their device's firmware version. Models with a
    single line stay unsuffixed.
    """
    siblings: dict[str, set[str]] = {}
    for model in DEVICE_MODELS.values():
        if model.protocol_class is None:
            continue
        siblings.setdefault(model.model_id, set()).add(model.protocol_version)

    options: dict[str, str] = {}
    for key, model in DEVICE_MODELS.items():
        if model.protocol_class is None:
            continue
        suffix = ""
        if len(siblings.get(model.model_id, set())) > 1:
            suffix = f" ({model.protocol_version} firmware)"
        options[key] = f"{model.name}{suffix}"

    return dict(sorted(options.items(), key=lambda kv: kv[1].lower()))


__all__ = [
    "ConnectionInfo",
    "DEVICE_MODELS",
    "DSeriesProtocol",
    "DeviceInfo",
    "LaserInfo",
    "RestProtocol",
    "S1Protocol",
    "UcpProtocol",
    "WSV2Protocol",
    "XtoolDeviceModel",
    "XtoolDeviceState",
    "XtoolProtocol",
    "VALIDATION_ERROR_PROTOCOL_FAILED",
    "VALIDATION_ERROR_UDP_NO_REPLY",
    "VALIDATION_ERROR_UNKNOWN_MODEL",
    "detect_model",
    "detect_models",
    "manual_model_options",
    "validate_connection",
    "validate_with_model",
]
