"""C1's optional sensor and inkjet diagnostic reads."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest

from custom_components.xtool.protocols.base import PairingFailed, PairingRequired
from custom_components.xtool.protocols.ucp.telemetry import read_c1_diagnostics

CAPTURE = json.loads((Path(__file__).parent / "models/c1_diagnostics_capture.json").read_text())
MAT_CAP = "/dev/sensor/mat_presence/main@1"
HEAD_CAP = "/dev/printing/head/slot_1@1"


class FakeProtocol:
    def __init__(self, responses=None, failures=None):
        self.responses = responses or {"mat": CAPTURE["mat"], "head": CAPTURE["head"], "type": CAPTURE["type"]}
        self.failures = failures or {}
        self.calls = []
        self.host = "192.0.2.69"
        self.active = 0
        self.max_active = 0

    async def invoke(self, capability, operation, params):
        self.calls.append((capability, operation, params))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        key = {(MAT_CAP, "GetStatus"): "mat", (HEAD_CAP, "GetStatus"): "head", (HEAD_CAP, "GetInkjetType"): "type"}[(capability, operation)]
        if key in self.failures:
            raise self.failures[key]
        return self.responses.get(key, {})


@pytest.mark.asyncio
async def test_reads_only_fixed_getters_and_keeps_mat_flags_independent():
    protocol = FakeProtocol()
    values = await read_c1_diagnostics(protocol)
    assert values["c1_mat_present"] is True
    assert values["c1_material_on_mat"] is False
    assert values["c1_inkjet_type"] == "pigment"
    assert values["inkjet_ink_c"] == 95.76088498
    assert values["inkjet_ink_m"] == 91.74682220909092
    assert values["inkjet_ink_y"] == 91.68316282
    assert values["inkjet_ink_k"] == 93.33948746901409
    assert "ip_address" not in values
    assert protocol.max_active <= 2
    assert sorted((capability, operation, tuple(params.items())) for capability, operation, params in protocol.calls) == sorted([
        (MAT_CAP, "GetStatus", ()),
        (HEAD_CAP, "GetStatus", ()),
        (HEAD_CAP, "GetInkjetType", ()),
    ])
    assert set(values) == {
        "c1_mat_present", "c1_material_on_mat", "c1_inkjet_type",
        "inkjet_ink_c", "inkjet_ink_m", "inkjet_ink_y", "inkjet_ink_k",
    }


@pytest.mark.asyncio
async def test_invalid_optional_data_clears_values_without_coercion_or_stale_state():
    protocol = FakeProtocol(
        responses={
            "mat": {"mat_present": 1, "material_on_mat": "false", "sensor_ok": False},
            "head": {"installed": True, "has_cartridge_signal": True,
                     "estimate_remaining_c_pct": True, "estimate_remaining_m_pct": math.inf,
                     "estimate_remaining_y_pct": 101, "estimate_remaining_k_pct": "90"},
            "type": {"type_name": " " * 256},
        }
    )
    values = await read_c1_diagnostics(protocol)
    assert values == {
        "c1_mat_present": None, "c1_material_on_mat": None, "c1_inkjet_type": None,
        "inkjet_ink_c": None, "inkjet_ink_m": None,
        "inkjet_ink_y": None, "inkjet_ink_k": None,
    }


@pytest.mark.asyncio
async def test_missing_head_or_failed_getter_clears_only_its_group():
    protocol = FakeProtocol(
        responses={"mat": CAPTURE["mat"], "head": {"installed": False}, "type": CAPTURE["type"]},
        failures={"type": RuntimeError("optional endpoint unavailable")},
    )
    values = await read_c1_diagnostics(protocol)
    assert values["c1_mat_present"] is True
    assert values["c1_material_on_mat"] is False
    assert values["c1_inkjet_type"] is None
    assert all(values[f"inkjet_ink_{c}"] is None for c in "cmyk")


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [PairingRequired("press"), PairingFailed("timeout")])
async def test_authentication_failures_propagate(exc):
    with pytest.raises(type(exc)):
        await read_c1_diagnostics(FakeProtocol(failures={"mat": exc}))


def test_ucp_diagnostic_entities_are_current_and_translation_complete(hass, config_entry):
    from homeassistant.const import EntityCategory

    from custom_components.xtool.protocols import DEVICE_MODELS
    from custom_components.xtool.protocols.base import XtoolDeviceState
    from custom_components.xtool.protocols.ucp.entities import (
        SENSOR_DESCRIPTIONS,
        build_ucp_binary_sensors,
        build_ucp_sensors,
    )
    from tests.conftest import build_coordinator

    model = next(model for model in DEVICE_MODELS.values() if model.name == "xTool C1")
    coordinator = build_coordinator(hass, model)
    coordinator.data = XtoolDeviceState(c1_mat_present=None, c1_material_on_mat=None)
    binary = {entity.unique_id.removeprefix("MXTEST0001_"): entity for entity in build_ucp_binary_sensors(coordinator)}
    for key in ("mat_present", "material_on_mat"):
        entity = binary[key]
        entity._restored_is_on = True
        assert entity.entity_category is EntityCategory.DIAGNOSTIC
        assert entity.entity_registry_enabled_default is True
        assert entity.is_on is None

    sensors = {entity.entity_description.key: entity for entity in build_ucp_sensors(coordinator)}
    for key in ("ip_address", "inkjet_type", "inkjet_ink_c", "inkjet_ink_m", "inkjet_ink_y", "inkjet_ink_k"):
        sensors[key]._restored_native_value = "stale"
        assert sensors[key].native_value is None
    assert sensors["ip_address"].entity_category is EntityCategory.DIAGNOSTIC
    assert sensors["inkjet_type"].entity_category is EntityCategory.DIAGNOSTIC
    assert {description.key for description in SENSOR_DESCRIPTIONS} >= {"ip_address", "inkjet_type"}

    expected_names = {"en": "Scanning", "de": "Scanvorgang"}
    for language, expected_name in expected_names.items():
        translation = json.loads((Path(__file__).parents[1] / "custom_components/xtool/translations" / f"{language}.json").read_text())
        assert "mat_present" in translation["entity"]["binary_sensor"]
        assert translation["entity"]["binary_sensor"]["material_on_mat"]["name"] == expected_name
        assert binary["material_on_mat"].translation_key == "material_on_mat"
        assert "inkjet_type" in translation["entity"]["sensor"]
        assert "ip_address" in translation["entity"]["sensor"]
