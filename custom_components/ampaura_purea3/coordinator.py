"""MQTT telemetry handling for Ampaura Purea 3."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_DEVICE_ID, CONF_TOPIC_GROUP, DOMAIN
from .protocol import (
    build_output_command,
    build_setting_command,
    extract_serial,
    parse_nova_message,
)

_LOGGER = logging.getLogger(__name__)
_STATE_MAX_AGE = 60.0
_COMMAND_TIMEOUT = 40.0
_ACK_TIMEOUT = 5.0
_SETTING_LENGTHS = {0x08: 2, 0x0E: 1, 0x10: 5, 0x20: 22}


def _new_request_id() -> bytes:
    """Return a random ID with the top bit clear, as in captured app commands."""
    return secrets.randbits(23).to_bytes(3, "little")


@dataclass(frozen=True)
class ApplianceData:
    """Values decoded from the appliance's MQTT messages."""

    serial: str | None = None
    battery_percentage: float | None = None
    solar_power: int | None = None
    ac_input_power: int | None = None
    dc_input_power: int | None = None
    ac_output_power: int | None = None
    dc_output_power: int | None = None
    usb_output_power: int | None = None
    notification_length: int | None = None
    output_state: int | None = None


class AmpauraCoordinator(DataUpdateCoordinator[ApplianceData]):
    """Subscribe to the station's binary MQTT telemetry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, logger=_LOGGER, name=DOMAIN)
        self.topic = f"EMS/{entry.data[CONF_TOPIC_GROUP]}/{entry.data[CONF_DEVICE_ID]}"
        self.command_topic = (
            f"EMS-PUB/{entry.data[CONF_TOPIC_GROUP]}/{entry.data[CONF_DEVICE_ID]}"
        )
        self.name = entry.title
        self.connected = False
        self.data = ApplianceData()
        self._unsubscribe: list[Callable[[], None]] = []
        self._output_updated_at: float | None = None
        self._output_version = 0
        self._connection_generation = 0
        self._cancel_output_expiry: Callable[[], None] | None = None
        self._command_lock = asyncio.Lock()
        self._command_event: asyncio.Event | None = None
        self._request_id: bytes | None = None
        self._acknowledged = False
        self._ack_output_version = 0
        self._settings: dict[int, bytes] = {}
        self._setting_times: dict[int, float] = {}
        self._setting_versions: dict[int, int] = {}
        self._setting_expiry: dict[int, Callable[[], None]] = {}
        self._setting_tag: int | None = None
        self._setting_ack_version = 0

    def setting_value(self, tag: int) -> bytes | None:
        """Return the last observed value of a supported setting."""
        return self._settings.get(tag)

    def setting_fresh(self, tag: int) -> bool:
        """Require live, recent telemetry for setting control."""
        updated_at = self._setting_times.get(tag)
        return (
            self.connected
            and updated_at is not None
            and time.monotonic() - updated_at <= _STATE_MAX_AGE
        )

    @property
    def max_charge_power(self) -> int | None:
        """Return the reported maximum charging power in watts."""
        record = self.setting_value(0x20)
        if record is None:
            return None
        maximum = int.from_bytes(record[16:18], "little")
        return maximum if maximum > 0 else None

    @property
    def output_state_fresh(self) -> bool:
        """Return whether output telemetry is recent enough to control."""
        return (
            self.connected
            and self.data.output_state is not None
            and self._output_updated_at is not None
            and time.monotonic() - self._output_updated_at <= _STATE_MAX_AGE
        )

    async def async_start(self) -> None:
        """Subscribe to MQTT messages and connection status."""
        self._unsubscribe.append(
            mqtt.async_subscribe_connection_status(self.hass, self._connection_changed)
        )
        subscribed = False
        try:
            self._unsubscribe.append(
                await mqtt.async_subscribe(
                    self.hass, self.topic, self._handle_message, qos=1, encoding=None
                )
            )
            subscribed = True
        finally:
            if not subscribed:
                self.async_shutdown()
        self.connected = mqtt.is_connected(self.hass)

    @callback
    def _connection_changed(self, connected: bool) -> None:
        """Reflect the connection to the configured MQTT broker."""
        self.connected = connected
        if not connected:
            self._connection_generation += 1
            self._output_updated_at = None
            if self._cancel_output_expiry is not None:
                self._cancel_output_expiry()
                self._cancel_output_expiry = None
            if self._command_event is not None:
                self._command_event.set()
            self._clear_setting_freshness()
        self.async_update_listeners()

    def _clear_setting_freshness(self) -> None:
        self._setting_times.clear()
        for cancel in self._setting_expiry.values():
            cancel()
        self._setting_expiry.clear()

    @callback
    def _setting_expired(self, tag: int) -> None:
        self._setting_expiry.pop(tag, None)
        self._setting_times.pop(tag, None)
        self.async_update_listeners()

    @callback
    def _output_expired(self, _now: object) -> None:
        """Invalidate output state when telemetry stops."""
        self._cancel_output_expiry = None
        self._output_updated_at = None
        self.async_update_listeners()

    @callback
    def _handle_message(self, message: mqtt.ReceiveMessage) -> None:
        """Update the confirmed telemetry without storing raw payloads."""
        if not isinstance(message.payload, bytes):
            _LOGGER.warning("Ignoring non-binary MQTT payload on %s", self.topic)
            return
        try:
            nova = parse_nova_message(message.payload)
        except ValueError as err:
            _LOGGER.warning("Ignoring invalid NOVA message on %s: %s", self.topic, err)
            return

        previous = self.data
        output_state = previous.output_state
        for record in nova.records:
            if (
                nova.frame_type == 2
                and not message.retain
                and record.metadata == b"\xff\x00\x00\x00"
                and record.tag in _SETTING_LENGTHS
                and len(record.value) == _SETTING_LENGTHS[record.tag]
            ):
                tag = record.tag
                self._settings[tag] = record.value
                self._setting_times[tag] = time.monotonic()
                self._setting_versions[tag] = self._setting_versions.get(tag, 0) + 1
                if tag in self._setting_expiry:
                    self._setting_expiry.pop(tag)()
                self._setting_expiry[tag] = async_call_later(
                    self.hass,
                    _STATE_MAX_AGE,
                    lambda _now, tag=tag: self._setting_expired(tag),
                )
                if self._command_event is not None:
                    self._command_event.set()
            if (
                self._setting_tag is not None
                and self._request_id is not None
                and not self._acknowledged
                and nova.frame_type == 2
                and not message.retain
                and nova.sequence.to_bytes(2, "little") + nova.subheader[:1]
                == self._request_id
                and nova.subheader[1:2] == b"\xff"
                and record.tag == self._setting_tag
                and record.metadata == b"\xff\x80\x00\x00"
                and not record.value
            ):
                self._acknowledged = True
                self._setting_ack_version = self._setting_versions.get(record.tag, 0)
                if self._command_event is not None:
                    self._command_event.set()
            if (
                nova.frame_type == 2
                and not message.retain
                and record.tag == 0x0A
                and record.metadata == b"\xff\x00\x00\x00"
                and len(record.value) == 1
            ):
                output_state = record.value[0]
                self._output_updated_at = time.monotonic()
                self._output_version += 1
                if self._cancel_output_expiry is not None:
                    self._cancel_output_expiry()
                self._cancel_output_expiry = async_call_later(
                    self.hass, _STATE_MAX_AGE, self._output_expired
                )
                if self._command_event is not None:
                    self._command_event.set()
            elif (
                self._request_id is not None
                and self._setting_tag is None
                and not self._acknowledged
                and nova.frame_type == 2
                and not message.retain
                and nova.sequence.to_bytes(2, "little") + nova.subheader[:1]
                == self._request_id
                and nova.subheader[1:2] == b"\xff"
                and record.tag == 0x0A
                and record.metadata == b"\xff\x80\x00\x00"
                and not record.value
            ):
                self._acknowledged = True
                self._ack_output_version = self._output_version
                if self._command_event is not None:
                    self._command_event.set()
        self.async_set_updated_data(
            ApplianceData(
                serial=extract_serial(message.payload) or previous.serial,
                battery_percentage=(
                    nova.battery_percentage
                    if nova.battery_percentage is not None
                    else previous.battery_percentage
                ),
                solar_power=(
                    nova.solar_power
                    if nova.solar_power is not None
                    else previous.solar_power
                ),
                ac_input_power=(
                    nova.ac_input_power
                    if nova.ac_input_power is not None
                    else previous.ac_input_power
                ),
                dc_input_power=(
                    nova.dc_input_power
                    if nova.dc_input_power is not None
                    else previous.dc_input_power
                ),
                ac_output_power=(
                    nova.ac_output_power
                    if nova.ac_output_power is not None
                    else previous.ac_output_power
                ),
                dc_output_power=(
                    nova.dc_output_power
                    if nova.dc_output_power is not None
                    else previous.dc_output_power
                ),
                usb_output_power=(
                    nova.usb_output_power
                    if nova.usb_output_power is not None
                    else previous.usb_output_power
                ),
                notification_length=len(message.payload),
                output_state=output_state,
            )
        )

    async def _async_send_command(
        self,
        payload: bytes,
        is_confirmed: Callable[[], bool],
        can_retry: Callable[[], bool],
        connection_generation: int,
    ) -> None:
        """Publish a command and wait for confirmation.

        The station occasionally ignores valid commands, so an unacknowledged
        command is sent once more. The retry is skipped if telemetry shows the
        value was changed elsewhere, since resending would undo that change.
        """
        event = self._command_event
        assert event is not None

        async def publish() -> None:
            await mqtt.async_publish(
                self.hass, self.command_topic, payload, qos=2, retain=False
            )

        await publish()
        retry_at = asyncio.get_running_loop().time() + _ACK_TIMEOUT
        retry_pending = True
        async with asyncio.timeout(_COMMAND_TIMEOUT):
            while True:
                if (
                    not self.connected
                    or self._connection_generation != connection_generation
                ):
                    raise HomeAssistantError("MQTT disconnected during command")
                if is_confirmed():
                    return
                if self._acknowledged:
                    retry_pending = False
                try:
                    async with asyncio.timeout_at(retry_at if retry_pending else None):
                        await event.wait()
                except TimeoutError:
                    retry_pending = False
                    if can_retry():
                        _LOGGER.debug("Command was not acknowledged; retrying once")
                        await publish()
                    continue
                event.clear()

    async def async_set_output(self, mask: int, enabled: bool) -> None:
        """Update one output while preserving other freshly reported bits."""
        async with self._command_lock:
            state = self.data.output_state
            if not self.output_state_fresh or state is None:
                raise HomeAssistantError("Recent output telemetry is required before control")
            target = state | mask if enabled else state & ~mask
            if target == state:
                return

            self._request_id = _new_request_id()
            self._acknowledged = False
            self._command_event = asyncio.Event()
            connection_generation = self._connection_generation
            confirmed = False
            try:
                await self._async_send_command(
                    build_output_command(target, self._request_id),
                    lambda: (
                        self._acknowledged
                        and self._output_version > self._ack_output_version
                        and self.data.output_state == target
                    ),
                    lambda: self.data.output_state in (state, target),
                    connection_generation,
                )
                confirmed = True
            except TimeoutError as err:
                raise HomeAssistantError(
                    "Output command was not acknowledged and confirmed by telemetry"
                ) from err
            finally:
                self._request_id = None
                self._command_event = None
                if not confirmed:
                    self._output_updated_at = None
                    self.async_update_listeners()

    async def async_set_setting(
        self, tag: int, update: Callable[[bytes], bytes]
    ) -> None:
        """Write a setting and wait for an acknowledgment and fresh telemetry."""
        async with self._command_lock:
            current = self.setting_value(tag)
            if not self.setting_fresh(tag) or current is None:
                raise HomeAssistantError("Recent setting telemetry is required before control")
            target = update(current)
            if len(target) != _SETTING_LENGTHS[tag]:
                raise HomeAssistantError("Invalid setting value")
            if target == current:
                return

            self._setting_tag = tag
            self._request_id = _new_request_id()
            self._acknowledged = False
            self._command_event = asyncio.Event()
            generation = self._connection_generation
            confirmed = False
            try:
                await self._async_send_command(
                    build_setting_command(tag, target, self._request_id),
                    lambda: (
                        self._acknowledged
                        and self._setting_versions.get(tag, 0) > self._setting_ack_version
                        and self.setting_value(tag) == target
                    ),
                    lambda: self.setting_value(tag) in (current, target),
                    generation,
                )
                confirmed = True
            except TimeoutError as err:
                raise HomeAssistantError(
                    "Setting command was not acknowledged and confirmed by telemetry"
                ) from err
            finally:
                self._setting_tag = None
                self._request_id = None
                self._command_event = None
                if not confirmed:
                    self._setting_times.pop(tag, None)
                    cancel = self._setting_expiry.pop(tag, None)
                    if cancel is not None:
                        cancel()
                    self.async_update_listeners()

    async def async_set_charge_power(self, watts: int) -> None:
        """Set charging power within the device-reported maximum."""

        def update(_current: bytes) -> bytes:
            maximum = self.max_charge_power
            if (
                not self.setting_fresh(0x20)
                or maximum is None
                or not 0 <= watts <= maximum
            ):
                raise HomeAssistantError("Charging power exceeds the current device limit")
            return watts.to_bytes(2, "little")

        await self.async_set_setting(0x08, update)

    @callback
    def async_shutdown(self) -> None:
        """Remove MQTT subscriptions."""
        self.connected = False
        self._output_updated_at = None
        self._connection_generation += 1
        self._clear_setting_freshness()
        if self._command_event is not None:
            self._command_event.set()
        while self._unsubscribe:
            self._unsubscribe.pop()()
        if self._cancel_output_expiry is not None:
            self._cancel_output_expiry()
            self._cancel_output_expiry = None
