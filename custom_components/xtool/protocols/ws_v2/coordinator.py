"""WS-V2 coordinator — owns the WSV2Protocol connection lifecycle."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace as dataclass_replace
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed

from ...coordinator import XtoolCoordinator
from ..base import AccessoryState, XtoolDeviceState
from .protocol import WSV2PairingFailed, WSV2PairingRequired

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor import BinarySensorEntity
    from homeassistant.components.button import ButtonEntity
    from homeassistant.components.camera import Camera
    from homeassistant.components.event import EventEntity
    from homeassistant.components.image import ImageEntity
    from homeassistant.components.light import LightEntity
    from homeassistant.components.number import NumberEntity
    from homeassistant.components.select import SelectEntity
    from homeassistant.components.sensor import SensorEntity
    from homeassistant.components.switch import SwitchEntity
    from homeassistant.components.update import UpdateEntity

_LOGGER = logging.getLogger(__name__)


# Studio's V2 ``ext_purifier`` peripheral speeds map 0..3 to the
# off/low/medium/high labels the accessory's speed-select uses.
_PURIFIER_SPEED_INT_TO_LABEL: dict[int, str] = {
    0: "off", 1: "low", 2: "medium", 3: "high",
}


class WSV2Coordinator(XtoolCoordinator):
    """Coordinator for the WS-V2 family (F1, F1U, F2 family, M1U, P2S, P3,
    MetalFab, Apparel Printer, F1 Lite, F1 Ultra V2 — anything that runs
    V2 firmware).

    Same lifecycle pattern as the legacy REST coordinator: open the
    protocol, periodically poll state into the shared
    ``XtoolDeviceState`` dataclass, hand state to entities through the
    coordinator's `_async_poll` hook.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Forward the model's ``firmware_machine_type`` so the V2 flash
        # handshake sends the right value.
        if hasattr(self.protocol, "set_machine_type"):
            self.protocol.set_machine_type(self.model.firmware_machine_type)
        # Hand the full XtoolDeviceModel to the protocol so its
        # ``poll_state`` can gate per-model peripheral queries (water,
        # gyro, drawer, IR LED, …).
        if hasattr(self.protocol, "set_model"):
            self.protocol.set_model(self.model)
        # Wire the push-notify callback so DEVICE_CONFIG / peripheral
        # pushes drain into ``self.data`` and re-render entities
        # immediately, without waiting for the next 5s poll cycle.
        if hasattr(self.protocol, "_push_notify"):
            self.protocol._push_notify = self._on_protocol_push

    def _on_protocol_push(self) -> None:
        """Fired by ``WSV2Protocol._dispatch_event`` after every push.

        Drains the protocol's ``_latest`` cache (laser fields) AND
        the ``_pending_accessory_updates`` queue (per-accessory
        M-code pushes) into ``self.data`` and emits a coordinator
        update so HA re-renders entities right away. Read-only /
        non-pushed fields stay at their last poll values; the next
        ``poll_state`` reconciles.
        """
        if self.data is None:
            return
        state = dataclass_replace(self.data)
        # Mypy: dynamic attribute is fine — only called for WSV2Protocol.
        self.protocol._apply_latest_to_state(state)  # type: ignore[attr-defined]
        self._drain_pending_accessory_pushes(state)
        self.data = state
        self._drain_protocol_events()
        # Not async_set_updated_data: that reschedules the poll timer,
        # so a device pushing faster than the scan interval (O1: every
        # second while printing) would starve poll_state indefinitely.
        self.async_update_listeners()

    def _drain_pending_accessory_pushes(
        self, state: XtoolDeviceState,
    ) -> None:
        """Move any queued ``/accessory/status`` push updates from
        the protocol into ``state.connected_accessories``.

        Called from both ``_poll_accessories`` (so the 5 s poll
        cycle merges) AND ``_on_protocol_push`` (so accessory
        pushes refresh entities instantly, mirroring how laser
        pushes already do post-v2.5.7).
        """
        if self.model.has_platform_accessories or self.model.has_listed_accessories:
            messages = self.protocol.pending_accessory_messages
            if messages:
                self.protocol.pending_accessory_messages = []
                self._merge_platform_accessory_messages(state, messages)
            return
        pending = getattr(self.protocol, "_pending_accessory_updates", None)
        if not pending:
            return
        updates, self.protocol._pending_accessory_updates = pending, []
        self._merge_accessory_push_updates(state, updates)

    async def _async_poll(self) -> XtoolDeviceState:
        # Always carry the last poll's field values forward so the
        # read-only entities (XtoolReadOnlyEntity) keep rendering
        # across a sustained outage. ``state.available`` is flipped
        # to True only on a successful poll below.
        if self.data:
            state = dataclass_replace(self.data)
        else:
            state = XtoolDeviceState()
        if self.protocol.connected and self.protocol.other_client_pairing:  # type: ignore[attr-defined]
            # Another client waits for the device's button: a request now
            # would end its pairing, so only the pushes show meanwhile
            self.protocol._apply_latest_to_state(state)  # type: ignore[attr-defined]
            return state
        state.available = False

        try:
            if not self.protocol.connected:
                await self.protocol.connect()
                # A new connection may be to a laser that was
                # power-cycled or updated meanwhile, even when it came
                # back before any poll failed: read the identity again.
                self._device_info_fetched = False

            # Re-attempt the machineInfo fetch each poll until it
            # actually returns identifying data — MetalFab's GET
            # /v1/device/machineInfo is empty on first call and only
            # populates after the `/device/info MACHINE_INFO INFO`
            # push lands a few hundred ms into the connection.
            if (
                self._should_fetch_device_info()
                or not self.serial_number
                or not self.firmware_version
            ):
                # Count the fetch as done only when the laser answered
                # with its identity. The serial and firmware are
                # pre-filled from the config entry, so checking them
                # here would end the retry even when machineInfo came
                # back empty.
                if await self._fetch_device_info():
                    self._device_info_fetched = True

            prev_status = self.data.status if self.data else None
            prev_alarm = self.data.alarm_present if self.data else False

            await self.protocol.poll_state(state)
            # A read the poll does not stop for may have been refused as
            # not authorized: then the device needs to be paired again
            self.protocol.raise_if_auth_rejected()  # type: ignore[attr-defined]

            state.available = True
            state.device_name = self.device_name
            state.serial_number = self.serial_number
            state.firmware_version = self.firmware_version
            state.laser = self.laser

            await self._poll_accessories(state)

            # A push that arrived while the accessories were read is
            # newer than this poll: apply it again, or the poll would
            # put back the state it replaced (an F2 Ultra UV went
            # Sleeping, Idle, Sleeping within 5 s when it fell asleep
            # during a poll).
            self.protocol._apply_latest_to_state(state)  # type: ignore[attr-defined]

            self._emit_status_transition_events(prev_status, state)
            self._emit_fire_warning_if_changed(prev_alarm, state.alarm_present)
            self._drain_protocol_events()

        except (WSV2PairingRequired, WSV2PairingFailed) as err:
            await self.protocol.disconnect()
            # Stops polling and starts HA's reauth flow, which walks the
            # user through the button press on the device.
            raise ConfigEntryAuthFailed(
                f"{self.device_name} needs to be paired again: {err}"
            ) from err
        except Exception as err:
            _LOGGER.debug("WS-V2 poll failed: %r", err)
            state.available = False
            if self.protocol.file_transfer_running:
                # Closing the connection would end the upload, and a
                # laser writing a firmware package answers late (an X1
                # paused up to 16 s): the next poll asks again on the
                # same connection.
                _LOGGER.debug("%s: a file is going up, keeping the connection", self.device_name)
            else:
                # Read the identity again after the next connect: the
                # laser may have been power-cycled or updated meanwhile.
                self._device_info_fetched = False
                await self.protocol.disconnect()

        # Set state on coordinator before dispatching new-accessory
        # entities so their ``available`` property reads the fresh data.
        if state.available:
            self.data = state
            self._dispatch_new_accessories()

        return state

    async def _poll_accessories(self, state: XtoolDeviceState) -> None:
        """Run the standard BT-accessory walk, then merge laser-state
        values into the AirPumpV2 / Purifier child-device accessory
        states so the laser-host control entities (air-assist gear
        defaults, close-delay, purifier check / continue / timeout,
        external-purifier speed) surface on the accessory's HA
        child device instead of on the laser itself.

        Per-model gated by ``has_air_assist_state`` / ``has_purifier_timeout``
        — those flags signal "this firmware exposes the laser-host
        endpoints for the accessory". When False (e.g. F2 Ultra UV
        whose AirPump V2 is fully BT-driven), the field merge is
        skipped and the accessory keeps its pure BT-tunneled
        wire surface.
        """
        if self.model.has_platform_accessories or self.model.has_listed_accessories:
            await self._poll_platform_accessories(state)
            self._drain_pending_accessory_pushes(state)
            return
        await super()._poll_accessories(state)
        # Drain queued `/accessory/status` push updates. Shared
        # helper used by ``_on_protocol_push`` too — see comment
        # there for why instant drain matters.
        self._drain_pending_accessory_pushes(state)
        accs = state.connected_accessories or {}
        model = self.model
        for acc in accs.values():
            if (
                acc.type_id in ("AirPump", "AirPumpV2")
                and model.has_air_assist_state
            ):
                # V2 firmware exposes air-pump state through the
                # laser's ``airassistV2`` peripheral push + the
                # device-config endpoints; merge those into the
                # accessory fields so the unified entity surface
                # mirrors what S1 already does.
                acc.fields.setdefault("gear", state.air_assist_level)
                acc.fields["connected"] = bool(state.air_assist_enabled)
                acc.fields["running"] = (
                    bool(state.air_assist_enabled)
                    and (state.air_assist_level or 0) > 0
                )
                acc.fields["close_delay"] = state.air_assist_close_delay
                acc.fields["air_assist_gear_cut"] = state.air_assist_gear_cut
                acc.fields["air_assist_gear_grave"] = (
                    state.air_assist_gear_grave
                )
            elif (
                acc.type_id in ("Purifier", "LargePurifier", "LargePurifierV3")
                and model.has_purifier_timeout
            ):
                acc.fields["purifier_speed"] = _PURIFIER_SPEED_INT_TO_LABEL.get(
                    int(state.purifier_speed or 0), "off",
                )
                if state.purifier_check is not None:
                    acc.fields["purifier_check"] = bool(state.purifier_check)
                if state.purifier_continue is not None:
                    acc.fields["purifier_continue"] = bool(
                        state.purifier_continue
                    )
                acc.fields["purifier_timeout"] = state.purifier_timeout
            elif acc.type_id in ("DuctFan", "DuctFanV3"):
                # Inline-fan post-run timer: laser-host
                # ``smokingFanDelay`` config drives the same value
                # Studio surfaces as "Time the inline fan continues
                # to work" on the IF2 accessory panel. Mirror it so
                # the per-accessory ``post_run`` Number reads (and
                # writes via ``M9085 T<seconds>`` — same key on the
                # laser-host wire path).
                if state.smoking_fan_duration is not None:
                    acc.fields["post_run_seconds"] = int(
                        state.smoking_fan_duration
                    )

    async def _poll_platform_accessories(self, state: XtoolDeviceState) -> None:
        """Accessories the laser lists itself (X1, M2), read by accessory id.

        Studio's platform 2.0 path: the connected entries of
        ``/v1/platform/accessories/list``, then each one's info M-code
        through ``/v1/platform/accessories/control`` (X1). With
        ``has_listed_accessories`` (M2) the info is the entry's
        ``common_status``, the accessory's last report, and nothing is
        passed to the accessory.
        """
        from ..accessories import ACCESSORY_DEFINITIONS

        by_id = {
            definition.platform_id: definition
            for definition in ACCESSORY_DEFINITIONS.values()
            if definition.platform_id is not None
        }
        try:
            listed = await self.protocol.platform_accessories()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Accessory list failed: %s", err)
            return
        prior = state.connected_accessories or {}
        now = asyncio.get_running_loop().time()
        found: dict[str, AccessoryState] = {}
        for entry in listed:
            definition = by_id.get(entry.get("dev_id"))
            if definition is None or not entry.get("status"):
                continue
            fields: dict[str, Any] = {}
            version = (entry.get("version") or {}).get("app_version")
            if version:
                fields["version"] = version
            reply = None
            if self.model.has_listed_accessories:
                head, _, report = str(entry.get("common_status") or "").strip().partition(" ")
                if head == definition.info_mcode:
                    reply = report.strip() or None
            elif definition.info_mcode:
                try:
                    reply = await self.protocol.accessory_command(
                        definition.platform_id, definition.info_mcode,
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Accessory %s %s failed: %s", definition.type_id, definition.info_mcode, err)
            if reply:
                try:
                    fields.update(definition.parse_info(reply))
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Accessory %s parse failed: %s — raw=%r", definition.type_id, err, reply)
            previous = next((a for a in prior.values() if a.type_id == definition.type_id), None)
            sn = str(fields.get("sn") or "") or (previous.sn if previous else "")
            if not sn:
                # Keyed by its serial number only: left out until its
                # info answers, or it would get a second device later
                _LOGGER.debug("Accessory %s left out until %s answers", definition.type_id, definition.info_mcode)
                continue
            if not reply and previous is not None:
                fields = {**previous.fields, **fields}
            found[f"{definition.type_id}:{sn}"] = AccessoryState(
                type_id=definition.type_id, sn=sn, fields=fields,
                last_seen=now, via_platform=True,
                listed_only=self.model.has_listed_accessories,
            )
        state.connected_accessories = found

    def _merge_platform_accessory_messages(
        self,
        state: XtoolDeviceState,
        messages: list[tuple[int, str]],
    ) -> None:
        """Apply the accessories' own reports (``/v1/project/accessory/message``).

        A report counts when it is the accessory's info M-code, e.g. the
        Fire Safety Set 2's ``M9033`` about every 2 s; other heads (the
        purifier's ``M9039``) are left to the poll.
        """
        from ..accessories import get_definition

        for accessory_id, message in messages:
            head, _, payload = message.strip().partition(" ")
            for acc in (state.connected_accessories or {}).values():
                definition = get_definition(acc.type_id)
                if (
                    definition is None
                    or definition.platform_id != accessory_id
                    or definition.info_mcode != head
                ):
                    continue
                try:
                    acc.fields.update(definition.parse_info(payload.strip()))
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Accessory %s report parse failed: %s — raw=%r", acc.type_id, err, message)

    def _merge_accessory_push_updates(
        self,
        state: XtoolDeviceState,
        updates: list[tuple[str, dict[str, Any]]],
    ) -> None:
        """Apply pending `/accessory/status` push updates into
        ``state.connected_accessories`` by matching each M-code head
        to the accessory type it belongs to.

        Mapping is conservative — gear-set acks (``M9064``,
        ``M9039``) only update accessory state when an instance of
        the owning type is already paired (we don't synthesise a
        connection from a single push without a prior M9098 walk).
        """
        if not state.connected_accessories:
            return
        # Map M-code head → tuple of type_ids that own it. Mirrors
        # the per-accessory ``info_mcode`` / writer wiring in
        # ``protocols/accessories/*``.
        from ..accessories.base import (
            MCODE_FAN_INFO,
            MCODE_FAN_SET_GEAR,
            MCODE_PURIFIER_INFO,
            MCODE_PURIFIER_SET_GEAR,
        )
        owners: dict[str, tuple[str, ...]] = {
            MCODE_FAN_INFO: ("DuctFan", "DuctFanV3", "AirPump", "AirPumpV2"),
            MCODE_FAN_SET_GEAR: ("DuctFan", "DuctFanV3"),
            MCODE_PURIFIER_INFO: (
                "Purifier", "LargePurifier", "LargePurifierV3",
                "BackpackPurifier",
            ),
            MCODE_PURIFIER_SET_GEAR: (
                "Purifier", "LargePurifier", "LargePurifierV3",
            ),
        }
        for head, fields in updates:
            if not fields:
                continue
            wanted_types = owners.get(head)
            if not wanted_types:
                _LOGGER.debug(
                    "WS-V2 /accessory/status push: no owner mapping for "
                    "M-code %s — dropping fields=%r",
                    head, fields,
                )
                continue
            matched: list[str] = []
            for acc in state.connected_accessories.values():
                if acc.type_id not in wanted_types:
                    continue
                for k, v in fields.items():
                    if v is None:
                        continue
                    acc.fields[k] = v
                matched.append(f"{acc.type_id}:{acc.sn}")
            if matched:
                _LOGGER.debug(
                    "WS-V2 /accessory/status push: merged %s into %s — "
                    "fields=%r",
                    head, ", ".join(matched), fields,
                )
            else:
                _LOGGER.debug(
                    "WS-V2 /accessory/status push: %s landed but no "
                    "paired accessory of type(s) %s — fields dropped "
                    "(fields=%r)",
                    head, wanted_types, fields,
                )

    async def _fetch_device_info(self) -> bool:
        """Read the identity; return True when the laser actually answered with it."""
        try:
            info = await self.protocol.get_device_info()
            if info.serial_number and not self.serial_number:
                self.serial_number = info.serial_number
            if info.laser_power_watts:
                self.laser = info.laser
            if info.main_firmware:
                self.firmware_version = info.main_firmware
            if info.mac_address:
                self.mac_address = info.mac_address
            if info.hardware_version:
                self._hardware_version = info.hardware_version
            if info.sku:
                self.sku = info.sku
            if info.machine_style:
                self.machine_style = info.machine_style
        except Exception as err:
            _LOGGER.debug("WS-V2 device info fetch failed: %s", err)
            return False
        return bool(info.main_firmware or info.serial_number)

    # --- Entity builders --------------------------------------------------

    def build_sensors(self) -> list["SensorEntity"]:
        from .entities import build_wsv2_sensors
        return build_wsv2_sensors(self)

    def build_binary_sensors(self) -> list["BinarySensorEntity"]:
        from .entities import build_wsv2_binary_sensors
        return build_wsv2_binary_sensors(self)

    def build_updates(self) -> list["UpdateEntity"]:
        from .entities import build_wsv2_updates
        return build_wsv2_updates(self)

    def build_switches(self) -> list["SwitchEntity"]:
        from .entities import build_wsv2_switches
        return build_wsv2_switches(self)

    def build_numbers(self) -> list["NumberEntity"]:
        from .entities import build_wsv2_numbers
        return build_wsv2_numbers(self)

    def build_selects(self) -> list["SelectEntity"]:
        from .entities import build_wsv2_selects
        return build_wsv2_selects(self)

    def build_lights(self) -> list["LightEntity"]:
        from .entities import build_wsv2_lights
        return build_wsv2_lights(self)

    def build_buttons(self) -> list["ButtonEntity"]:
        from .entities import build_wsv2_buttons
        return build_wsv2_buttons(self)

    def build_cameras(self) -> list["Camera"]:
        from .entities import build_wsv2_cameras
        return build_wsv2_cameras(self)

    def build_images(self) -> list["ImageEntity"]:
        from .entities import build_wsv2_images
        return build_wsv2_images(self)

    def build_events(self) -> list["EventEntity"]:
        from .entities import build_wsv2_events
        return build_wsv2_events(self)

    # --- Event emission (V2-specific transitions + push drain) ----------

    def _emit_status_transition_events(
        self,
        prev_status: "Any",
        state: XtoolDeviceState,
    ) -> None:
        """Detect job + error transitions on the V2 firmware Status
        edge. The mapping intentionally mirrors how V2 firmware drives
        ``XtoolStatus`` via the ``P_*`` codes consumed in
        ``WSV2_MODE_MAP``.
        """
        from ...const import XtoolStatus

        new_status = state.status
        if new_status is None or new_status == prev_status:
            return

        running = {
            XtoolStatus.PROCESSING,
            XtoolStatus.WORKING_API,
            XtoolStatus.WORKING_BUTTON,
        }
        idle_like = {
            XtoolStatus.OFF,
            XtoolStatus.IDLE,
            XtoolStatus.SLEEPING,
            XtoolStatus.INITIALIZING,
            XtoolStatus.PROCESSING_READY,
            XtoolStatus.FOCUSING,
            XtoolStatus.WARMING_UP,
        }
        framing = {XtoolStatus.FRAMING}
        errors = {
            XtoolStatus.ERROR_LIMIT:         "limit",
            XtoolStatus.ERROR_LASER_CONTROL: "laser_control",
            XtoolStatus.ERROR_LASER_MODULE:  "laser_module",
            XtoolStatus.ERROR_TILT:          "tilt",
            XtoolStatus.ERROR_MOVING:        "moving",
        }

        # Job lifecycle. ``started`` / ``finished`` / ``framing_*``
        # are emitted directly from the protocol push handler
        # (``WSV2Protocol._maybe_emit_job_event``) so fast jobs that
        # complete within a single poll cycle still surface an event.
        # Track that via ``protocol._last_push_job_event`` so the
        # poll-cycle detector here skips a duplicate emit for the
        # same event-kind/task pair.
        push_emit = getattr(self.protocol, "_last_push_job_event", None)
        task_key = state.task_id or ""

        def _push_already_fired(kind: str) -> bool:
            return push_emit == (task_key, kind)

        if (
            prev_status in idle_like
            and new_status in running
            and not _push_already_fired("started")
        ):
            self._emit_event(
                "job", "started",
                {"task_id": state.task_id} if state.task_id else None,
            )
        elif prev_status in running and new_status == XtoolStatus.PAUSED:
            self._emit_event("job", "paused", {"task_id": state.task_id})
        elif prev_status == XtoolStatus.PAUSED and new_status in running:
            self._emit_event("job", "resumed", {"task_id": state.task_id})
        elif (
            prev_status in (running | {XtoolStatus.PAUSED})
            and new_status == XtoolStatus.FINISHED
            and not _push_already_fired("finished")
        ):
            self._emit_event(
                "job", "finished",
                {
                    "task_id": state.task_id,
                    "duration": state.last_job_time_seconds or state.task_time,
                },
            )
        elif new_status == XtoolStatus.CANCELLING:
            self._emit_event("job", "cancelled", {"task_id": state.task_id})

        # Framing — orthogonal to job lifecycle. Push handler fires
        # ``framing_started`` / ``framing_finished`` directly; this
        # block stays as a fallback for transitions the push didn't
        # catch (deduped by ``_push_already_fired``).
        if (
            prev_status not in framing
            and new_status in framing
            and not _push_already_fired("framing_started")
        ):
            self._emit_event("job", "framing_started", None)
        if (
            prev_status in framing
            and new_status not in framing
            and not _push_already_fired("framing_finished")
        ):
            self._emit_event("job", "framing_finished", None)

        # Errors — fire on every entry into an ERROR_* state. The
        # ``emergency_stop`` sub-event is push-driven (see protocol
        # ``_dispatch_push`` for ``/emergency/status``).
        if new_status in errors:
            self._emit_event("error", errors[new_status], None)

    def _emit_fire_warning_if_changed(
        self, prev: bool, new: bool,
    ) -> None:
        """Edge detector for ``state.alarm_present`` on V2.

        On WS-V2 the ``/v1/device/alarms`` list is generic — we
        cannot distinguish fire from a non-fire alarm without an
        alarm-type subfield. The dedicated ``emergency_stop`` push
        already routes to the ``error`` event, so this catch-all is
        the closest fire-specific signal V2 currently offers.
        """
        if bool(prev) == bool(new):
            return
        if self.model.has_generic_alarms:
            return
        self._emit_event(
            "fire_warning",
            "triggered" if new else "cleared",
            None,
        )

    def _drain_protocol_events(self) -> None:
        """Forward V2 push events the protocol queued during the WS
        reader loop into HA's dispatcher.

        Currently surfaces:

        - Button presses pushed on ``/button/status BUTTON``.
        - Emergency-stop transitions on ``/emergency/status``.

        The protocol stores them in ``protocol._pending_events`` —
        each entry is a ``(kind, event_type, attrs)`` tuple. The
        coordinator drains the list every poll under the event-loop
        thread so ``async_dispatcher_send`` is safe to call.
        """
        pending = getattr(self.protocol, "_pending_events", None)
        if not pending:
            return
        # Atomically swap so concurrent push handlers don't lose events.
        events, self.protocol._pending_events = pending, []
        for kind, event_type, attrs in events:
            self._emit_event(kind, event_type, attrs)
