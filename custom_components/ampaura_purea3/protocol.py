"""Small, capture-backed pieces of the Purea 3 NOVA protocol."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SERIAL_PATTERN = re.compile(rb"\bAMP[A-Z0-9]{6,20}\b")
_TOPIC_COMPONENT_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


def valid_topic_component(value: str) -> bool:
    """Reject MQTT wildcards and topic separators in a device identifier."""
    return _TOPIC_COMPONENT_PATTERN.fullmatch(value) is not None


@dataclass(frozen=True)
class NovaRecord:
    """A record decoded from a NOVA message body."""

    tag: int
    metadata: bytes
    value: bytes


@dataclass(frozen=True)
class NovaMessage:
    """A NOVA frame and the complete records available in its body."""

    frame_type: int
    sequence: int
    subheader: bytes
    records: tuple[NovaRecord, ...]
    complete: bool

    @property
    def battery_percentage(self) -> float | None:
        """Return the observed state of charge, in tenths of a percent."""
        if self.frame_type != 2:
            return None
        for record in reversed(self.records):
            if (
                record.tag == 0x05
                and record.metadata == b"\xff\x00\x00\x00"
                and len(record.value) == 22
            ):
                tenths = int.from_bytes(record.value[:2], "little")
                if tenths <= 1000:
                    return tenths / 10
        return None

    def _telemetry_value(self, tag: int, length: int) -> bytes | None:
        """Return the latest telemetry record with the expected layout."""
        if self.frame_type != 2:
            return None
        for record in reversed(self.records):
            if (
                record.tag == tag
                and record.metadata == b"\xff\x00\x00\x00"
                and len(record.value) == length
            ):
                return record.value
        return None

    def _mppt_power(self, mode: int) -> int | None:
        """Return MPPT input power, or zero if another source is in use.

        Solar and DC charging share one reading; byte 25 identifies the source.
        """
        value = self._telemetry_value(0x23, 54)
        if value is None:
            return None
        return int.from_bytes(value[7:9], "little") if value[25] == mode else 0

    @property
    def solar_power(self) -> int | None:
        """Return the solar input power in watts."""
        return self._mppt_power(1)

    @property
    def dc_input_power(self) -> int | None:
        """Return the DC (car) charging input power in watts."""
        return self._mppt_power(0)

    @property
    def ac_input_power(self) -> int | None:
        """Return the inverter's active AC input power in watts."""
        value = self._telemetry_value(0x21, 81)
        return int.from_bytes(value[6:8], "little") if value is not None else None

    @property
    def ac_output_power(self) -> int | None:
        """Return the inverter's active AC output power in watts."""
        value = self._telemetry_value(0x21, 81)
        return int.from_bytes(value[14:16], "little") if value is not None else None

    @property
    def dc_output_power(self) -> int | None:
        """Return the combined power of both 12 V outputs in watts."""
        value = self._telemetry_value(0x22, 62)
        if value is None:
            return None
        return int.from_bytes(value[17:19], "little") + int.from_bytes(
            value[23:25], "little"
        )

    @property
    def usb_output_power(self) -> int | None:
        """Return the 24 V bus power (USB and wireless charging) in watts."""
        value = self._telemetry_value(0x22, 62)
        return int.from_bytes(value[11:13], "little") if value is not None else None


def parse_nova_message(payload: bytes) -> NovaMessage:
    """Parse a NOVA frame and its length-prefixed records."""
    if len(payload) < 32 or payload[:4] != b"NOVA":
        raise ValueError("Invalid or truncated NOVA frame")

    declared_length = int.from_bytes(payload[16:18], "little")
    if declared_length != len(payload) - 22:
        raise ValueError("NOVA frame length does not match its header")

    records: list[NovaRecord] = []
    offset = 32
    while offset < len(payload):
        if offset + 8 > len(payload):
            break
        tag = int.from_bytes(payload[offset : offset + 2], "little")
        value_length = int.from_bytes(payload[offset + 6 : offset + 8], "little")
        value_start = offset + 8
        value_end = value_start + value_length
        if value_end > len(payload):
            break

        records.append(
            NovaRecord(
                tag=tag,
                metadata=payload[offset + 2 : offset + 6],
                value=payload[value_start:value_end],
            )
        )
        offset = value_end

    return NovaMessage(
        frame_type=payload[6],
        sequence=int.from_bytes(payload[22:24], "little"),
        subheader=payload[24:32],
        records=tuple(records),
        complete=offset == len(payload),
    )


def extract_serial(payload: bytes) -> str | None:
    """Extract the appliance serial visible in captured NOVA notifications."""
    match = _SERIAL_PATTERN.search(payload)
    if match is None:
        return None
    return match.group().decode("ascii")


def crc16_x25(data: bytes) -> int:
    """Return the CRC-16/X-25 checksum used by NOVA frames."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def build_setting_command(tag: int, value: bytes, request_id: bytes) -> bytes:
    """Build a single-record write command.

    The station silently ignores commands unless both checksums are valid:
    bytes 18-19 cover the body (byte 22 onward) and bytes 20-21 cover the
    header (bytes 0-19, including the body checksum).
    """
    if (
        not 0 <= tag <= 0xFFFF
        or len(value) > 0xFFFF - 18
        or len(request_id) != 3
    ):
        raise ValueError("Invalid command fields")
    body = (
        request_id
        + bytes.fromhex("7f 01 00 00 00 00 00")
        + tag.to_bytes(2, "little")
        + bytes.fromhex("ff 80 00 00")
        + len(value).to_bytes(2, "little")
        + value
    )
    header = (
        bytes.fromhex("4e 4f 56 41 00 01 01 00 00 00 02 00 00 00 00 00")
        + len(body).to_bytes(2, "little")
        + crc16_x25(body).to_bytes(2, "little")
    )
    return header + crc16_x25(header).to_bytes(2, "little") + body


def build_output_command(state: int, request_id: bytes) -> bytes:
    """Build the captured output-state command format."""
    if not 0 <= state <= 0xFF:
        raise ValueError("Invalid output command fields")
    return build_setting_command(0x0A, bytes([state]), request_id)
