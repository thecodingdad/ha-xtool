"""Model registry entries for the UCP family."""

from __future__ import annotations

from ..base import XtoolDeviceModel
from .coordinator import UcpCoordinator
from .protocol import UcpProtocol

# xTool C1 (DQ003): cutting plotter with a print head (slot A) and a
# blade, pen or foil tool (slot B). Studio's ``ext.json``: protocol
# ``UCP``, channel ``connect-rpc`` on port 23333, secure, token exchange.
XTOOL_C1 = XtoolDeviceModel(
    model_id="C1",
    name="xTool C1",
    protocol_version="UCP",
    protocol_class=UcpProtocol,
    coordinator_class=UcpCoordinator,
    # ListDevices' deviceCode; the name can be changed on the device
    discovery_match=("DQ003",),
    # Studio's C1 extension (``firmwareContentId``)
    firmware_content_id="xTool-dq003-firmware",
)

UCP_MODELS = (XTOOL_C1,)
