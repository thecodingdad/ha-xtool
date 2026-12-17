"""Optional C1 sensor and inkjet telemetry reads."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from ..base import PairingFailed, PairingRequired
from .protocol import UcpUnauthorized

_LOGGER = logging.getLogger(__name__)
_MAT_CAPABILITY = "/dev/sensor/mat_presence/main@1"
_HEAD_CAPABILITY = "/dev/printing/head/slot_1@1"
_MAX_CONCURRENT_READS = 2
_INK_COLORS = "cmyk"


def _is_common_ink_type(ink_type: Any) -> bool:
    return (type(ink_type) in (int, float) and ink_type in (0, 1)) or (
        type(ink_type) is str and ink_type in ("0", "1")
    )


def _invalid(field: str, reason: str, value: Any) -> None:
    """Log only controlled metadata; never include device-provided content."""
    _LOGGER.debug("C1 telemetry field=%s reason=%s value_type=%s length=%s",
                  field, reason, type(value).__name__, len(value) if isinstance(value, str) else "n/a")


def _boolean(value: Any, field: str) -> bool | None:
    if type(value) is bool:
        return value
    _invalid(field, "wrong_type", value)
    return None


def _bounded_text(value: Any, field: str) -> str | None:
    if not isinstance(value, str):
        _invalid(field, "wrong_type", value)
        return None
    if not value.strip():
        _invalid(field, "empty", value)
        return None
    if len(value) > 255:
        _invalid(field, "excessive_length", value)
        return None
    return value


def _percentage(value: Any, field: str) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _invalid(field, "wrong_type", value)
        return None
    if isinstance(value, int):
        if not 0 <= value <= 100:
            _invalid(field, "out_of_range", value)
            return None
    elif not math.isfinite(value):
        _invalid(field, "non_finite", value)
        return None
    if not 0 <= value <= 100:
        _invalid(field, "out_of_range", value)
        return None
    return float(value)


def _vector_levels(value: Any, field: str) -> dict[str, float | None]:
    if not isinstance(value, list):
        _invalid(field, "wrong_type", value)
        return {}
    if len(value) != 4:
        _invalid(field, "invalid_length", value)
        return {}
    # Studio's normalized vector order is black, magenta, cyan, yellow.
    return {color: _percentage(value[index], f"{field}[{index}]")
            for index, color in enumerate("kmcy")}


def _summary_levels(summary: Any) -> tuple[Any, dict[str, float | None]]:
    if not isinstance(summary, dict):
        return None, {color: None for color in _INK_COLORS}
    status = summary.get("ink_status")
    if not isinstance(status, dict):
        return None, {color: None for color in _INK_COLORS}
    ink_type = status.get("inkjet_type")
    if type(ink_type) not in (int, float, str):
        if "inkjet_type" in status:
            _invalid("ink_status.inkjet_type", "wrong_type", ink_type)
        return ink_type, {color: None for color in _INK_COLORS}
    if isinstance(ink_type, float) and not math.isfinite(ink_type):
        _invalid("ink_status.inkjet_type", "non_finite", ink_type)
        return ink_type, {color: None for color in _INK_COLORS}
    if isinstance(ink_type, str) and not ink_type.strip():
        _invalid("ink_status.inkjet_type", "empty", ink_type)
        return ink_type, {color: None for color in _INK_COLORS}
    remaining = status.get("remaining")
    vector = _vector_levels(status["remaining_pct"], "ink_status.remaining_pct") if "remaining_pct" in status else {}
    levels: dict[str, float | None] = {}
    for color in _INK_COLORS:
        color_data = remaining.get(color) if isinstance(remaining, dict) else None
        pct = color_data.get("pct") if isinstance(color_data, dict) else None
        field_value = (_percentage(pct, f"ink_status.remaining.{color}.pct")
                       if isinstance(color_data, dict) and "pct" in color_data else None)
        levels[color] = field_value if field_value is not None else vector.get(color)
    return ink_type, levels


async def read_c1_diagnostics(protocol: Any, summary: Any = None) -> dict[str, str | float | bool | None]:
    """Read fixed C1 diagnostics, preferring validated current summary levels."""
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
        except TimeoutError:
            _LOGGER.debug("C1 telemetry field=%s.%s reason=timeout", capability, operation)
            return None
        except Exception as err:
            _LOGGER.debug("C1 telemetry field=%s.%s reason=read_error error_type=%s",
                          capability, operation, type(err).__name__)
            return None
        if not isinstance(result, dict):
            _invalid(f"{capability}.{operation}", "wrong_response_type", result)
            return None
        return result

    ink_type, summary_values = _summary_levels(summary)
    valid_summary = _is_common_ink_type(ink_type)
    complete_summary = valid_summary and all(summary_values[color] is not None for color in _INK_COLORS)
    mat_task = asyncio.create_task(read(_MAT_CAPABILITY, "GetStatus"))
    type_task = asyncio.create_task(read(_HEAD_CAPABILITY, "GetInkjetType"))
    head_task = None if complete_summary else asyncio.create_task(read(_HEAD_CAPABILITY, "GetStatus"))
    tasks = [mat_task, type_task] + ([head_task] if head_task else [])
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, (PairingRequired, PairingFailed)):
            raise result
    mat_result = results[0] if isinstance(results[0], dict) else None
    type_result = results[1] if isinstance(results[1], dict) else None
    head_result = results[2] if head_task is not None and isinstance(results[2], dict) else None

    values: dict[str, str | float | bool | None] = {
        "c1_mat_present": None, "c1_material_on_mat": None,
        "c1_inkjet_type": None,
        **{f"inkjet_ink_{color}": None for color in _INK_COLORS},
    }
    if mat_result is not None:
        if mat_result.get("sensor_ok") is True:
            left = _boolean(mat_result.get("left"), "mat.left")
            right = _boolean(mat_result.get("right"), "mat.right")
            back = _boolean(mat_result.get("back"), "mat.back")
            values["c1_mat_present"] = left and right if left is not None and right is not None else None
            values["c1_material_on_mat"] = back
        elif mat_result.get("sensor_ok") is not False:
            _invalid("mat.sensor_ok", "unhealthy_or_missing", mat_result.get("sensor_ok"))

    if type_result is not None:
        values["c1_inkjet_type"] = _bounded_text(type_result.get("type_name"), "inkjet_type.type_name")

    head_vector = (_vector_levels(head_result["remaining_pct"], "head.remaining_pct")
                   if head_result is not None and "remaining_pct" in head_result else {})
    common = _is_common_ink_type(ink_type)
    for color in _INK_COLORS:
        summary_value = summary_values[color]
        head_value = None
        if (head_result is not None and head_result.get("installed") is True
                and head_result.get("has_cartridge_signal") is True):
            key = f"estimate_remaining_{color}_pct"
            if key in head_result:
                head_value = _percentage(head_result[key], f"head.{key}")
            if head_value is None:
                head_value = head_vector.get(color)
        # Studio prefers summary for numeric/string common types; other types
        # prefer head, retaining summary only as a fallback.
        preferred, fallback = ((summary_value, head_value) if common else (head_value, summary_value))
        values[f"inkjet_ink_{color}"] = preferred if preferred is not None else fallback
    return values