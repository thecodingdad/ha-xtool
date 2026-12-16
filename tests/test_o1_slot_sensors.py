"""O1 cartridge and print-head sensors are added when their slots report.

An O1 that is asleep when the entry loads answers the first poll without
cartridges or print heads; those sensors used to be missing until a
reload.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant

from custom_components.xtool.protocols.base import XtoolDeviceState
from custom_components.xtool.protocols.ws_v2 import XTOOL_O1_OMNI_WSV2

from .conftest import build_coordinator

CYAN = {"exist": True, "full_ml": 250.0, "remain_ml": 125.0, "percent": 50.0, "name": "UV Cyan"}
EMPTY_SLOT = {"exist": False, "full_ml": None, "remain_ml": None, "percent": None}


def _sensor_ids(entities) -> list[str]:
    return sorted(e.unique_id.split("_", 1)[1] for e in entities)


def test_sensors_follow_slots_that_report_later(hass: HomeAssistant, config_entry) -> None:
    coordinator = build_coordinator(hass, XTOOL_O1_OMNI_WSV2)
    add = MagicMock()
    coordinator.register_platform_add("sensor", add)
    # Asleep: the first poll has no cartridges and no print heads
    coordinator.data = XtoolDeviceState(available=True)

    built = coordinator.build_sensors()

    keys = {e.translation_key for e in built}
    assert "active_alarms" in keys
    assert not keys & {"ink_cartridge", "moisturizing_tank", "print_head_temperature"}

    coordinator.data = replace(
        coordinator.data,
        ink_cartridges={"1_1": dict(CYAN), "2_5": dict(EMPTY_SLOT)},
        moisturizing_tanks={"1": dict(CYAN)},
        print_head_temperatures={1: 31.5, 2: 30.0},
    )
    coordinator.async_update_listeners()

    add.assert_called_once()
    assert _sensor_ids(add.call_args.args[0]) == [
        "ink_1_1", "moisturizing_1", "print_head_1_temperature",
        "print_head_2_temperature",
    ]

    # Later updates add nothing twice
    add.reset_mock()
    coordinator.async_update_listeners()
    add.assert_not_called()

    # A cartridge installed in the empty slot gets its sensor
    coordinator.data = replace(
        coordinator.data,
        ink_cartridges={**coordinator.data.ink_cartridges, "2_5": dict(CYAN)},
    )
    coordinator.async_update_listeners()
    add.assert_called_once()
    assert _sensor_ids(add.call_args.args[0]) == ["ink_2_5"]


def test_slots_known_at_setup_are_built_at_once(hass: HomeAssistant, config_entry) -> None:
    coordinator = build_coordinator(hass, XTOOL_O1_OMNI_WSV2)
    add = MagicMock()
    coordinator.register_platform_add("sensor", add)
    coordinator.data = XtoolDeviceState(
        available=True,
        ink_cartridges={"1_1": dict(CYAN)},
        print_head_temperatures={1: 31.5},
    )

    built = coordinator.build_sensors()
    coordinator.async_update_listeners()

    assert "ink_1_1" in {e.unique_id.split("_", 1)[1] for e in built}
    add.assert_not_called()
