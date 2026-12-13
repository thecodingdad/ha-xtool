"""Model registry entries for the UCP family."""

from __future__ import annotations

from ..base import XtoolDeviceModel
from .coordinator import UcpCoordinator
from .protocol import UcpProtocol

# Studio's C1 extension: device code DQ003, protocol "UCP", Connect-RPC
# on port 23333 with pairing (``ext.json``).
XTOOL_C1 = XtoolDeviceModel(
    model_id="C1",
    name="xTool C1",
    protocol_class=UcpProtocol,
    coordinator_class=UcpCoordinator,
    # Read only: no write path is verified on the device yet
    is_read_only=True,
    # No M-code tunnel to Bluetooth accessories on this firmware
    has_bt_accessories=False,
    protocol_version="UCP",
    # The device announces itself as ``xTool_C1_<id>``
    discovery_match=("DQ003", "xTool_C1"),
)
