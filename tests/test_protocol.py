"""Tests for capture-backed Ampaura protocol helpers."""

import importlib.util
import json
from pathlib import Path
import sys
import unittest

_PROTOCOL_PATH = (
    Path(__file__).parents[1]
    / "custom_components"
    / "ampaura_purea3"
    / "protocol.py"
)
_SPEC = importlib.util.spec_from_file_location("ampaura_protocol", _PROTOCOL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_PROTOCOL = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _PROTOCOL
_SPEC.loader.exec_module(_PROTOCOL)
extract_serial = _PROTOCOL.extract_serial
parse_nova_message = _PROTOCOL.parse_nova_message
valid_topic_component = _PROTOCOL.valid_topic_component


def _mppt(watts: int, mode: int) -> bytes:
    return bytes(7) + watts.to_bytes(2, "little") + bytes(16) + bytes([mode]) + bytes(28)


class ProtocolTests(unittest.TestCase):
    """Verify the observed query and identity parsing."""

    def test_topic_components_reject_wildcards_and_separators(self) -> None:
        self.assertTrue(valid_topic_component("24902A500000087"))
        for value in ("", "a/b", "+", "#", " space", "a" * 129):
            with self.subTest(value=value):
                self.assertFalse(valid_topic_component(value))

    def test_setup_description_has_no_topic_placeholder_tags(self) -> None:
        component = _PROTOCOL_PATH.parent
        for path in (component / "strings.json", component / "translations" / "en.json"):
            with self.subTest(path=path):
                translations = json.loads(path.read_text(encoding="utf-8"))
                description = translations["config"]["step"]["user"]["description"]
                self.assertNotIn("<", description)
                self.assertNotIn(">", description)

    def test_extract_serial_from_notification(self) -> None:
        notification = b"\x00NOVA\x00AMP24902000087\x00"

        self.assertEqual(extract_serial(notification), "AMP24902000087")

    def test_ignores_non_serial_values(self) -> None:
        self.assertIsNone(extract_serial(b"NOVA\x00status\x00"))

    def test_parse_periodic_state_of_charge_record(self) -> None:
        body = bytes.fromhex("00 80 01 00 00 00 00 00")
        body += bytes.fromhex("05 00 ff 00 00 00 16 00 62 02") + bytes(20)
        body += bytes.fromhex("0f 00 ff 00 00 00 01 00 64")
        body += bytes.fromhex("04 00 ff 00 00 00 0f 00")
        body += b"AMP24902000087\x00"
        frame = bytearray(b"NOVA\x00\x01\x02\x00")
        frame.extend(bytes.fromhex("00 00 40 00 00 00 00 00"))
        frame.extend((len(body) + 2).to_bytes(2, "little"))
        frame.extend(bytes.fromhex("00 00 00 00 01 00"))
        frame.extend(body)

        message = parse_nova_message(bytes(frame))

        self.assertEqual(message.frame_type, 0x02)
        self.assertEqual(message.battery_percentage, 61.0)
        self.assertTrue(message.complete)

    def test_parse_truncated_record_without_discarding_complete_records(self) -> None:
        body = bytes.fromhex("00 80 01 00 00 00 00 00")
        body += bytes.fromhex("05 00 ff 00 00 00 16 00 58 02") + bytes(20)
        body += bytes.fromhex("07 00 ff 00 00 00 b8 00")
        frame = bytearray(b"NOVA\x00\x01\x02\x00")
        frame.extend(bytes.fromhex("00 00 40 00 00 00 00 00"))
        frame.extend((len(body) + 2).to_bytes(2, "little"))
        frame.extend(bytes.fromhex("00 00 00 00 01 00"))
        frame.extend(body)

        message = parse_nova_message(bytes(frame))

        self.assertEqual(message.battery_percentage, 60.0)
        self.assertFalse(message.complete)

    def test_charge_requires_telemetry_record_and_valid_range(self) -> None:
        record = _PROTOCOL.NovaRecord
        message = _PROTOCOL.NovaMessage
        valid = b"\xff\x00\x00\x00"
        for raw, expected in ((0, 0), (1, 0.1), (1000, 100), (1001, None)):
            with self.subTest(raw=raw):
                item = record(5, valid, raw.to_bytes(2, "little") + bytes(20))
                self.assertEqual(
                    message(2, 0, bytes(8), (item,), True).battery_percentage,
                    expected,
                )
        for item in (
            record(15, valid, b"\x64"),
            record(5, valid, bytes(21)),
            record(5, b"\xff\x80\x00\x00", bytes(22)),
        ):
            self.assertIsNone(
                message(2, 0, bytes(8), (item,), True).battery_percentage
            )
        item = record(5, valid, bytes(22))
        self.assertIsNone(
            message(1, 0, bytes(8), (item,), True).battery_percentage
        )

    def test_solar_power_record(self) -> None:
        record = _PROTOCOL.NovaRecord
        message = _PROTOCOL.NovaMessage
        metadata = b"\xff\x00\x00\x00"
        for watts in (0, 508, 511):
            with self.subTest(watts=watts):
                data = _mppt(watts, mode=1)
                item = record(0x23, metadata, data)
                self.assertEqual(
                    message(2, 0, bytes(8), (item,), True).solar_power, watts
                )
        for item in (
            record(0x23, metadata, bytes(53)),
            record(0x23, b"\xff\x80\x00\x00", bytes(54)),
            record(0x22, metadata, bytes(54)),
        ):
            self.assertIsNone(message(2, 0, bytes(8), (item,), True).solar_power)
        item = record(0x23, metadata, bytes(54))
        self.assertIsNone(message(1, 0, bytes(8), (item,), True).solar_power)

    def test_mppt_mode_separates_solar_and_dc_input(self) -> None:
        for mode, solar, dc in ((1, 484, 0), (0, 0, 484), (2, 0, 0)):
            with self.subTest(mode=mode):
                item = _PROTOCOL.NovaRecord(0x23, b"\xff\0\0\0", _mppt(484, mode))
                message = _PROTOCOL.NovaMessage(2, 0, bytes(8), (item,), True)
                self.assertEqual(message.solar_power, solar)
                self.assertEqual(message.dc_input_power, dc)

    def test_captured_solar_record(self) -> None:
        value = bytes.fromhex(
            "0008006c033700e401fe015f00e501bb00bf04bf047c027c02016c0c6c0c7101f1"
        ) + bytes(21)
        item = _PROTOCOL.NovaRecord(0x23, b"\xff\0\0\0", value)
        message = _PROTOCOL.NovaMessage(2, 0, bytes(8), (item,), True)
        self.assertEqual(message.solar_power, 484)
        self.assertEqual(message.dc_input_power, 0)
        self.assertIsNone(message.ac_input_power)

    def test_ac_input_is_not_confused_with_ac_output(self) -> None:
        # Captured with AC output on (119.6 V, 4.3 A, 504 W) and no AC input.
        value = bytes.fromhex("00020000000000000000ac042b00f8015902") + bytes(63)
        for watts in (0, 1200):
            with self.subTest(watts=watts):
                data = value[:6] + watts.to_bytes(2, "little") + value[8:]
                item = _PROTOCOL.NovaRecord(0x21, b"\xff\0\0\0", data)
                message = _PROTOCOL.NovaMessage(2, 0, bytes(8), (item,), True)
                self.assertEqual(message.ac_input_power, watts)
                self.assertEqual(message.ac_output_power, 504)
                self.assertIsNone(message.dc_input_power)

    def test_dc_and_usb_output_power(self) -> None:
        # Captured with DC and USB on (23.9 V bus, 13.2 V outputs) and no load.
        captured = bytes.fromhex(
            "00000000000000ef0000000000840001000000840000000000"
        ) + bytes(37)
        loaded = bytearray(captured)
        loaded[11:13] = (300).to_bytes(2, "little")
        loaded[17:19] = (260).to_bytes(2, "little")
        loaded[23:25] = (15).to_bytes(2, "little")
        for value, dc, usb in ((captured, 0, 0), (bytes(loaded), 275, 300)):
            with self.subTest(dc=dc, usb=usb):
                item = _PROTOCOL.NovaRecord(0x22, b"\xff\0\0\0", value)
                message = _PROTOCOL.NovaMessage(2, 0, bytes(8), (item,), True)
                self.assertEqual(message.dc_output_power, dc)
                self.assertEqual(message.usb_output_power, usb)
                self.assertIsNone(message.ac_output_power)

    def test_rejects_mismatched_message_length(self) -> None:
        with self.assertRaises(ValueError):
            parse_nova_message(b"NOVA" + bytes(28))

    def test_crc16_x25_check_value(self) -> None:
        self.assertEqual(_PROTOCOL.crc16_x25(b"123456789"), 0x906E)

    def test_build_commands_match_captured_app_frames(self) -> None:
        """Rebuild app commands the station acknowledged, checksums included."""
        prefix = "4e4f56410001010000000200000000001"
        for name, frame in (
            ("AC on", "3006b9b8d1937dc1c7f0100000000000a00ff800000010001"),
            ("AC and DC on", "3004c3659095ba8257f0100000000000a00ff80000001000f"),
            ("outputs off", "3005510e40ffd06177f0100000000000a00ff800000010000"),
            ("normal charging", "3002160c7eb43886d7f0100000000000e00ff800000010001"),
            ("584 W limit", "4008f7088996087397f0100000000000800ff80000002004802"),
            (
                "breathing light",
                "700560f16bf7eba227f0100000000001000ff8000000500023243ec80",
            ),
        ):
            with self.subTest(name=name):
                captured = bytes.fromhex(prefix + frame)
                record = parse_nova_message(captured).records[0]
                self.assertEqual(
                    _PROTOCOL.build_setting_command(
                        record.tag, record.value, captured[22:25]
                    ),
                    captured,
                )
                if record.tag == 0x0A:
                    self.assertEqual(
                        _PROTOCOL.build_output_command(
                            record.value[0], captured[22:25]
                        ),
                        captured,
                    )


if __name__ == "__main__":
    unittest.main()
