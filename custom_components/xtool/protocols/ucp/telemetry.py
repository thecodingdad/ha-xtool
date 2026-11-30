"""Optional C1 sensor and inkjet telemetry reads."""

from __future__ import annotations

import asyncio
import math
from typing import Any

from ..base import PairingFailed, PairingRequired
from .protocol import UcpUnauthorized

_MAT_CAPABILITY = "/dev/sensor/mat_presence/main@1"
_HEAD_CAPABILITY = "/dev/printing/head/slot_1@1"
_MAX_CONCURRENT_READS = 2


def _boolean(value: Any) -> bool | None:
    return value if type(value) is bool else None


def _bounded_text(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        return None
    return value


def _percentage(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not 0 <= value <= 100:
        return None
    return float(value)


async def read_c1_diagnostics(protocol: Any) -> dict[str, str | float | bool | None]:
    """Read fixed C1 diagnostics; unsupported optional reads stay unavailable.

    Pairing errors remain actionable for the coordinator. Other failures are
    deliberately swallowed per getter, so one optional endpoint cannot break
    the primary state poll or retain an earlier reading.
    """
    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_READS)

    async def read(capability: str, operation: str) -> dict[str, Any] | None:
        try:
            async with asyncio.timeout(3):
                async with semaphore:
                    result = await protocol.invoke(capability, operation, {})
        except (PairingRequired, PairingFailed):
            raise
        except UcpUnauthorized as err:
            raise PairingRequired(str(err)) from err
        except Exception:
            return None
        return result if isinstance(result, dict) else None

    results = await asyncio.gather(
        read(_MAT_CAPABILITY, "GetStatus"),
        read(_HEAD_CAPABILITY, "GetStatus"),
        read(_HEAD_CAPABILITY, "GetInkjetType"),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, (PairingRequired, PairingFailed)):
            raise result
    mat_result, head_result, type_result = (
        result if isinstance(result, dict) else None for result in results
    )

    values: dict[str, str | float | bool | None] = {
        "c1_mat_present": None,
        "c1_material_on_mat": None,
        "c1_inkjet_type": None,
        "inkjet_ink_c": None,
        "inkjet_ink_m": None,
        "inkjet_ink_y": None,
        "inkjet_ink_k": None,
    }

    if mat_result is not None and mat_result.get("sensor_ok") is True:
        values["c1_mat_present"] = _boolean(mat_result.get("mat_present"))
        values["c1_material_on_mat"] = _boolean(mat_result.get("material_on_mat"))

    if (
        head_result is not None
        and head_result.get("installed") is True
        and head_result.get("has_cartridge_signal") is True
    ):
        for color in "cmyk":
            values[f"inkjet_ink_{color}"] = _percentage(
                head_result.get(f"estimate_remaining_{color}_pct"),
            )
        if type_result is not None:
            values["c1_inkjet_type"] = _bounded_text(type_result.get("type_name"))

    return values
