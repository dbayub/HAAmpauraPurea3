"""Focused tests for MQTT subscription and telemetry handling."""

import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

_COMPONENT = Path(__file__).parents[1] / "custom_components" / "ampaura_purea3"
_PACKAGE = "ampaura_mqtt_test"


def _load_module(name: str):
    spec = importlib.util.spec_from_file_location(
        f"{_PACKAGE}.{name}", _COMPONENT / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _nova(records: bytes) -> bytes:
    body = bytes.fromhex("00 80 01 00 00 00 00 00") + records
    frame = bytearray(bytes.fromhex("4e 4f 56 41 00 01 02 00"))
    frame.extend(bytes.fromhex("00 00 40 00 00 00 00 00"))
    frame.extend((len(body) + 2).to_bytes(2, "little"))
    frame.extend(bytes.fromhex("00 00 00 00 01 00"))
    frame.extend(body)
    return bytes(frame)


def _message(payload: bytes, *, retain: bool = False):
    return types.SimpleNamespace(payload=payload, retain=retain)


def _output(value: int) -> bytes:
    return _nova(bytes.fromhex("0a 00 ff 00 00 00 01 00") + bytes([value]))


def _ack(command: bytes) -> bytes:
    response = bytearray(command[:40])
    response[6] = 2
    response[10] = 0x10
    response[16:18] = (len(response) - 22).to_bytes(2, "little")
    response[25] = 0xFF
    response[38:40] = b"\x00\x00"
    return bytes(response)


def _setting(tag: int, value: bytes) -> bytes:
    return _nova(
        tag.to_bytes(2, "little")
        + bytes.fromhex("ff 00 00 00")
        + len(value).to_bytes(2, "little")
        + value
    )


class _Coordinator:
    def __init__(self, hass, **kwargs):
        self.hass = hass
        self.last_update_success = True
        self.updates = 0

    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    def async_set_updated_data(self, data):
        self.data = data
        self.updates += 1

    def async_update_listeners(self):
        self.updates += 1


class _CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    @property
    def available(self):
        return True


class MqttCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    """Verify binary subscriptions, state updates, and cleanup."""

    def setUp(self):
        self.modules = patch.dict(sys.modules, {})
        self.modules.start()
        self.addCleanup(self.modules.stop)

        package = types.ModuleType(_PACKAGE)
        package.__path__ = [str(_COMPONENT)]
        sys.modules[_PACKAGE] = package
        for name in (
            "homeassistant",
            "homeassistant.components",
            "homeassistant.components.mqtt",
            "homeassistant.components.sensor",
            "homeassistant.components.switch",
            "homeassistant.components.select",
            "homeassistant.components.number",
            "homeassistant.components.light",
            "homeassistant.config_entries",
            "homeassistant.const",
            "homeassistant.core",
            "homeassistant.exceptions",
            "homeassistant.helpers",
            "homeassistant.helpers.event",
            "homeassistant.helpers.device_registry",
            "homeassistant.helpers.entity_platform",
            "homeassistant.helpers.update_coordinator",
        ):
            sys.modules[name] = types.ModuleType(name)

        mqtt = sys.modules["homeassistant.components.mqtt"]
        mqtt.async_subscribe = AsyncMock()
        mqtt.async_subscribe_connection_status = Mock()
        mqtt.is_connected = Mock(return_value=True)
        mqtt.async_wait_for_mqtt_client = AsyncMock(return_value=True)
        mqtt.async_publish = AsyncMock()
        sys.modules["homeassistant.components"].mqtt = mqtt
        sys.modules["homeassistant.config_entries"].ConfigEntry = object
        sys.modules["homeassistant.const"].Platform = types.SimpleNamespace(
            SENSOR="sensor", SWITCH="switch", SELECT="select", NUMBER="number",
            LIGHT="light",
        )
        sys.modules["homeassistant.const"].PERCENTAGE = "%"
        sys.modules["homeassistant.const"].UnitOfPower = types.SimpleNamespace(WATT="W")
        sys.modules["homeassistant.core"].HomeAssistant = object
        sys.modules["homeassistant.core"].callback = lambda fn: fn
        sys.modules["homeassistant.exceptions"].ConfigEntryError = type(
            "ConfigEntryError", (Exception,), {}
        )
        sys.modules["homeassistant.exceptions"].ConfigEntryNotReady = type(
            "ConfigEntryNotReady", (Exception,), {}
        )
        sys.modules["homeassistant.exceptions"].HomeAssistantError = type(
            "HomeAssistantError", (Exception,), {}
        )
        self.call_later = Mock(side_effect=lambda *args: Mock())
        sys.modules["homeassistant.helpers.event"].async_call_later = self.call_later
        sys.modules[
            "homeassistant.helpers.update_coordinator"
        ].DataUpdateCoordinator = _Coordinator
        sys.modules[
            "homeassistant.helpers.update_coordinator"
        ].CoordinatorEntity = _CoordinatorEntity
        sys.modules["homeassistant.components.switch"].SwitchEntity = type(
            "SwitchEntity", (), {}
        )
        select = sys.modules["homeassistant.components.select"]
        select.SelectEntity = type("SelectEntity", (), {})
        number = sys.modules["homeassistant.components.number"]
        number.NumberEntity = type("NumberEntity", (), {})
        number.NumberDeviceClass = types.SimpleNamespace(POWER="power")
        number.NumberMode = types.SimpleNamespace(SLIDER="slider")
        light = sys.modules["homeassistant.components.light"]
        light.LightEntity = type("LightEntity", (), {})
        light.LightEntityFeature = types.SimpleNamespace(EFFECT=1)
        light.ColorMode = types.SimpleNamespace(RGB="rgb")
        light.ATTR_BRIGHTNESS = "brightness"
        light.ATTR_EFFECT = "effect"
        light.ATTR_RGB_COLOR = "rgb_color"
        sensor = sys.modules["homeassistant.components.sensor"]
        sensor.SensorEntity = type("SensorEntity", (), {})
        sensor.SensorDeviceClass = types.SimpleNamespace(BATTERY="battery", POWER="power")
        sensor.SensorStateClass = types.SimpleNamespace(MEASUREMENT="measurement")
        sys.modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
        sys.modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
        _load_module("const")
        _load_module("protocol")
        self.module = _load_module("coordinator")
        self.integration = _load_module("__init__")
        self.mqtt = mqtt
        self.entry = types.SimpleNamespace(
            data={"topic_group": "49152", "device_id": "device123"},
            title="Station",
        )
        self.hass = object()

    async def test_binary_subscription_updates_and_cleans_up(self):
        unsubscribe = Mock()
        unsubscribe_status = Mock()
        self.mqtt.async_subscribe.return_value = unsubscribe
        self.mqtt.async_subscribe_connection_status.return_value = unsubscribe_status
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)

        await coordinator.async_start()

        self.mqtt.async_subscribe.assert_awaited_once_with(
            self.hass,
            "EMS/49152/device123",
            coordinator._handle_message,
            qos=1,
            encoding=None,
        )
        payload = _nova(
            bytes.fromhex("05 00 ff 00 00 00 16 00 76 02") + bytes(20)
            + bytes.fromhex("0f 00 ff 00 00 00 01 00 64")
            + bytes.fromhex("04 00 ff 00 00 00 0f 00")
            + b"AMP24902000087\x00"
        )
        coordinator._handle_message(_message(payload))
        self.assertEqual(coordinator.data.battery_percentage, 63.0)
        self.assertEqual(coordinator.data.serial, "AMP24902000087")
        self.assertEqual(coordinator.data.notification_length, len(payload))

        coordinator._handle_message(
            _message(_nova(bytes.fromhex("0a 00 ff 80 00 00 00 00")))
        )
        self.assertEqual(coordinator.data.battery_percentage, 63.0)
        self.assertEqual(coordinator.data.serial, "AMP24902000087")

        coordinator._connection_changed(False)
        self.assertFalse(coordinator.connected)
        coordinator._connection_changed(True)
        self.assertTrue(coordinator.connected)
        coordinator.async_shutdown()
        unsubscribe.assert_called_once_with()
        unsubscribe_status.assert_called_once_with()

    async def test_invalid_payloads_do_not_overwrite_state(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator._handle_message(
            _message(
                _nova(bytes.fromhex("05 00 ff 00 00 00 16 00 9e 02") + bytes(20))
            )
        )
        with self.assertLogs(self.module.__name__, level="WARNING"):
            coordinator._handle_message(_message(b"bad"))
            coordinator._handle_message(_message("not bytes"))
        self.assertEqual(coordinator.data.battery_percentage, 67)
        self.assertEqual(coordinator.updates, 1)

    async def test_solar_power_updates_and_preserves_zero(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)

        def solar_record(watts):
            return (
                bytes.fromhex("23 00 ff 00 00 00 36 00")
                + bytes(7)
                + watts.to_bytes(2, "little")
                + bytes(16)
                + b"\x01"
                + bytes(28)
            )

        coordinator._handle_message(_message(_nova(solar_record(511))))
        self.assertEqual(coordinator.data.solar_power, 511)
        coordinator._handle_message(
            _message(_nova(bytes.fromhex("0e 00 ff 00 00 00 01 00 00")))
        )
        self.assertEqual(coordinator.data.solar_power, 511)
        coordinator._handle_message(_message(_nova(solar_record(0))))
        self.assertEqual(coordinator.data.solar_power, 0)
        self.assertEqual(coordinator.data.dc_input_power, 0)
        self.assertIsNone(coordinator.data.ac_input_power)
        ac_record = (
            bytes.fromhex("21 00 ff 00 00 00 51 00")
            + bytes(6)
            + (1200).to_bytes(2, "little")
            + bytes(73)
        )
        coordinator._handle_message(_message(_nova(ac_record)))
        coordinator._handle_message(_message(_nova(solar_record(511))))
        self.assertEqual(coordinator.data.ac_input_power, 1200)
        self.assertEqual(coordinator.data.ac_output_power, 0)
        outputs = bytearray(62)
        outputs[11] = 30
        outputs[17] = 40
        outputs[23] = 20
        coordinator._handle_message(
            _message(_nova(bytes.fromhex("22 00 ff 00 00 00 3e 00") + outputs))
        )
        coordinator._handle_message(_message(_nova(solar_record(511))))
        self.assertEqual(coordinator.data.usb_output_power, 30)
        self.assertEqual(coordinator.data.dc_output_power, 60)

    async def test_solar_sensor_exposes_reported_watts(self):
        sensor = _load_module("sensor")
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.data = self.module.ApplianceData(
            solar_power=508,
            ac_input_power=1200,
            dc_input_power=90,
            ac_output_power=504,
            dc_output_power=60,
            usb_output_power=0,
        )
        self.entry.entry_id = "entry-1"
        hass = types.SimpleNamespace(data={"ampaura_purea3": {"entry-1": coordinator}})
        add_entities = Mock()
        await sensor.async_setup_entry(hass, self.entry, add_entities)
        solar, *others = add_entities.call_args.args[0][2:]
        self.assertEqual(
            {sensor._attr_translation_key: sensor.native_value for sensor in others},
            {
                "ac_input_power": 1200,
                "dc_input_power": 90,
                "ac_output_power": 504,
                "dc_output_power": 60,
                "usb_output_power": 0,
            },
        )
        self.assertEqual(solar._attr_unique_id, "entry-1_solar_power")
        self.assertEqual(solar.native_value, 508)
        self.assertEqual(solar._attr_device_class, "power")
        self.assertEqual(solar._attr_native_unit_of_measurement, "W")
        self.assertEqual(solar._attr_state_class, "measurement")

    async def test_settings_confirm_and_preserve_light_fields(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        energy = bytes(16) + (1000).to_bytes(2, "little") + bytes(4)
        for tag, value in (
            (0x20, energy),
            (0x08, (3440).to_bytes(2, "little")),
            (0x0E, b"\x00"),
            (0x10, bytes.fromhex("00 32 43 ec 80")),
        ):
            coordinator._handle_message(_message(_setting(tag, value)))

        async def publish(_hass, _topic, payload, **_kwargs):
            tag = int.from_bytes(payload[32:34], "little")
            value = payload[40:]
            coordinator._handle_message(_message(_ack(payload)))
            coordinator._handle_message(_message(_setting(tag, value)))

        self.mqtt.async_publish.side_effect = publish
        self.entry.entry_id = "entry-1"
        _load_module("entity")
        select = _load_module("select").AmpauraChargeMode(coordinator, self.entry)
        number = _load_module("number").AmpauraChargePower(coordinator, self.entry)
        light = _load_module("light").AmpauraAmbientLight(coordinator, self.entry)
        self.assertEqual(select.current_option, "fast")
        self.assertEqual(number.native_max_value, 1000)
        self.assertFalse(light.is_on)
        await select.async_select_option("normal")
        await number.async_set_native_value(584.0)
        await light.async_turn_on(effect="Colorful breathing")
        self.assertEqual(select.current_option, "normal")
        self.assertEqual(number.native_value, 584)
        self.assertEqual(light.effect, "Breathing (chroma)")
        self.assertEqual(light.rgb_color, (67, 236, 128))
        self.assertEqual(
            self.mqtt.async_publish.await_args.args[2][40:],
            bytes.fromhex("05 32 43 ec 80"),
        )
        await light.async_turn_on(brightness=255, rgb_color=(10, 20, 30))
        self.assertEqual(
            self.mqtt.async_publish.await_args.args[2][40:],
            bytes.fromhex("05 64 0a 14 1e"),
        )
        await light.async_turn_off()
        self.assertEqual(
            self.mqtt.async_publish.await_args.args[2][40:],
            bytes.fromhex("00 64 0a 14 1e"),
        )

    async def test_light_effects_send_and_report_captured_modes(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(
            _message(_setting(0x10, bytes.fromhex("00 32 43 ec 80")))
        )

        async def publish(_hass, _topic, payload, **_kwargs):
            coordinator._handle_message(_message(_ack(payload)))
            coordinator._handle_message(_message(_setting(0x10, payload[40:])))

        self.mqtt.async_publish.side_effect = publish
        self.entry.entry_id = "entry-1"
        _load_module("entity")
        light = _load_module("light").AmpauraAmbientLight(coordinator, self.entry)

        for effect, mode in (
            ("Always on", 1),
            ("Breathing", 2),
            ("Breathing (chroma)", 5),
            ("Flashing", 3),
            ("SOS", 4),
            ("Steady", 1),
            ("Colorful breathing", 5),
        ):
            with self.subTest(effect=effect):
                self.assertIn(effect, light._attr_effect_list)
                await light.async_turn_on(effect=effect)
                payload = self.mqtt.async_publish.await_args.args[2]
                self.assertEqual(payload[40:], bytes([mode, 50, 67, 236, 128]))
                self.assertEqual(
                    light.effect,
                    {1: "Always on", 2: "Breathing", 5: "Breathing (chroma)",
                     3: "Flashing", 4: "SOS"}[mode],
                )

        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with self.assertRaisesRegex(error, "Unknown ambient light effect"):
            await light.async_turn_on(effect="Not an effect")
        self.assertEqual(self.mqtt.async_publish.await_count, 7)

    async def test_setting_requires_fresh_state_and_device_power_limit(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        coordinator._handle_message(_message(_setting(0x08, b"\x00\x00"), retain=True))
        with self.assertRaisesRegex(error, "Recent setting telemetry"):
            await coordinator.async_set_charge_power(584)
        coordinator._handle_message(_message(_setting(0x08, b"\x00\x00")))
        with self.assertRaisesRegex(error, "device limit"):
            await coordinator.async_set_charge_power(584)
        energy = bytes(16) + (1000).to_bytes(2, "little") + bytes(4)
        coordinator._handle_message(_message(_setting(0x20, energy)))
        with self.assertRaisesRegex(error, "device limit"):
            await coordinator.async_set_charge_power(1001)
        self.mqtt.async_publish.assert_not_awaited()

    async def test_setting_ack_requires_matching_later_telemetry(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_setting(0x0E, b"\x00")))

        async def publish(_hass, _topic, payload, **_kwargs):
            coordinator._handle_message(_message(_setting(0x0E, b"\x01")))
            coordinator._handle_message(_message(_ack(payload)))

        self.mqtt.async_publish.side_effect = publish
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with patch.object(self.module, "_COMMAND_TIMEOUT", 0.01):
            with self.assertRaisesRegex(error, "not acknowledged and confirmed"):
                await coordinator.async_set_setting(0x0E, lambda _: b"\x01")
        self.assertFalse(coordinator.setting_fresh(0x0E))

    async def test_setting_ignores_retained_and_unrelated_acknowledgments(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_setting(0x0E, b"\x00")))

        async def publish(_hass, _topic, payload, **_kwargs):
            coordinator._handle_message(_message(_ack(payload), retain=True))
            unrelated = bytearray(_ack(payload))
            unrelated[32:34] = b"\x0a\x00"
            coordinator._handle_message(_message(bytes(unrelated)))
            coordinator._handle_message(_message(_setting(0x0E, b"\x01")))

        self.mqtt.async_publish.side_effect = publish
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with patch.object(self.module, "_COMMAND_TIMEOUT", 0.01):
            with self.assertRaisesRegex(error, "not acknowledged and confirmed"):
                await coordinator.async_set_setting(0x0E, lambda _: b"\x01")
        self.assertFalse(coordinator.setting_fresh(0x0E))

    async def test_setting_and_output_commands_are_serialized(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_setting(0x0E, b"\x00")))
        coordinator._handle_message(_message(_output(0)))
        first_published = asyncio.Event()
        second_published = asyncio.Event()

        async def publish(_hass, _topic, _payload, **_kwargs):
            if self.mqtt.async_publish.await_count == 1:
                first_published.set()
            else:
                second_published.set()

        self.mqtt.async_publish.side_effect = publish
        first = asyncio.create_task(
            coordinator.async_set_setting(0x0E, lambda _: b"\x01")
        )
        await first_published.wait()
        second = asyncio.create_task(coordinator.async_set_output(1, True))
        await asyncio.sleep(0)
        self.assertEqual(self.mqtt.async_publish.await_count, 1)
        payload = self.mqtt.async_publish.await_args.args[2]
        coordinator._handle_message(_message(_ack(payload)))
        coordinator._handle_message(_message(_setting(0x0E, b"\x01")))
        await first
        await second_published.wait()
        payload = self.mqtt.async_publish.await_args.args[2]
        coordinator._handle_message(_message(_ack(payload)))
        coordinator._handle_message(_message(_output(1)))
        await second

    async def test_switch_commands_preserve_bits_and_serialize(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0x0E)))
        first_published = asyncio.Event()
        second_published = asyncio.Event()

        async def publish(_hass, topic, _payload, **kwargs):
            self.assertEqual(topic, "EMS-PUB/49152/device123")
            self.assertEqual(kwargs, {"qos": 2, "retain": False})
            if self.mqtt.async_publish.await_count == 1:
                first_published.set()
            else:
                second_published.set()

        self.mqtt.async_publish.side_effect = publish
        first = asyncio.create_task(coordinator.async_set_output(0x01, True))
        await first_published.wait()
        second = asyncio.create_task(coordinator.async_set_output(0x70, True))
        await asyncio.sleep(0)
        self.assertEqual(self.mqtt.async_publish.await_count, 1)
        payload = self.mqtt.async_publish.await_args.args[2]
        coordinator._handle_message(_message(_ack(payload)))
        coordinator._handle_message(_message(_output(payload[-1])))
        await first
        await second_published.wait()
        payload = self.mqtt.async_publish.await_args.args[2]
        coordinator._handle_message(_message(_ack(payload)))
        coordinator._handle_message(_message(_output(payload[-1])))
        await second
        payloads = [call.args[2] for call in self.mqtt.async_publish.await_args_list]
        self.assertEqual([payload[-1] for payload in payloads], [0x0F, 0x7F])
        self.assertEqual(coordinator.data.output_state, 0x7F)

    async def test_retained_or_stale_state_cannot_control(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0), retain=True))
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with self.assertRaisesRegex(error, "Recent output telemetry"):
            await coordinator.async_set_output(1, True)
        coordinator._handle_message(_message(_output(0)))
        coordinator._output_expired(None)
        with self.assertRaisesRegex(error, "Recent output telemetry"):
            await coordinator.async_set_output(1, True)
        self.mqtt.async_publish.assert_not_awaited()

    async def test_timeout_invalidates_state_even_after_early_telemetry(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0)))

        async def publish(_hass, _topic, payload, **_kwargs):
            coordinator._handle_message(_message(_output(1)))
            coordinator._handle_message(_message(_ack(payload)))

        self.mqtt.async_publish.side_effect = publish
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with patch.object(self.module, "_COMMAND_TIMEOUT", 0.01):
            with self.assertRaisesRegex(error, "not acknowledged and confirmed"):
                await coordinator.async_set_output(1, True)
        self.assertFalse(coordinator.output_state_fresh)

    async def test_unacknowledged_command_is_retried_once(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0)))

        async def publish(_hass, _topic, payload, **_kwargs):
            if self.mqtt.async_publish.await_count == 2:
                coordinator._handle_message(_message(_ack(payload)))
                coordinator._handle_message(_message(_output(1)))

        self.mqtt.async_publish.side_effect = publish
        with patch.object(self.module, "_ACK_TIMEOUT", 0.01):
            await coordinator.async_set_output(1, True)
        first, second = self.mqtt.async_publish.await_args_list
        self.assertEqual(first, second)
        self.assertTrue(coordinator.output_state_fresh)

    async def test_retry_is_limited_and_skipped_when_unsafe(self):
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        for name, acknowledge, reported, expected in (
            ("no response", False, None, 2),
            ("acknowledged", True, None, 1),
            ("changed elsewhere", False, 0x70, 1),
        ):
            with self.subTest(name=name):
                self.mqtt.async_publish.reset_mock()
                coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
                coordinator.connected = True
                coordinator._handle_message(_message(_output(0)))

                async def publish(_hass, _topic, payload, **_kwargs):
                    if acknowledge:
                        coordinator._handle_message(_message(_ack(payload)))
                    if reported is not None:
                        coordinator._handle_message(_message(_output(reported)))

                self.mqtt.async_publish.side_effect = publish
                with (
                    patch.object(self.module, "_ACK_TIMEOUT", 0.01),
                    patch.object(self.module, "_COMMAND_TIMEOUT", 0.05),
                    self.assertRaisesRegex(error, "not acknowledged and confirmed"),
                ):
                    await coordinator.async_set_output(1, True)
                self.assertEqual(self.mqtt.async_publish.await_count, expected)

    async def test_disconnect_during_command_fails_without_retry(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0)))

        async def publish(_hass, _topic, _payload, **_kwargs):
            coordinator._connection_changed(False)

        self.mqtt.async_publish.side_effect = publish
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with self.assertRaisesRegex(error, "disconnected"):
            await coordinator.async_set_output(1, True)
        self.assertEqual(self.mqtt.async_publish.await_count, 1)

    async def test_disconnect_invalidates_output_state(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(1)))
        coordinator._connection_changed(False)
        coordinator._connection_changed(True)
        self.assertFalse(coordinator.output_state_fresh)

    async def test_unrelated_acknowledgment_is_not_accepted(self):
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0)))

        async def publish(_hass, _topic, payload, **_kwargs):
            response = bytearray(_ack(payload))
            response[22] ^= 1
            coordinator._handle_message(_message(bytes(response)))
            coordinator._handle_message(_message(_output(1)))

        self.mqtt.async_publish.side_effect = publish
        error = sys.modules["homeassistant.exceptions"].HomeAssistantError
        with patch.object(self.module, "_COMMAND_TIMEOUT", 0.01):
            with self.assertRaisesRegex(error, "not acknowledged and confirmed"):
                await coordinator.async_set_output(1, True)
        self.assertFalse(coordinator.output_state_fresh)

    async def test_switch_entities_report_state_and_forward_controls(self):
        switch = _load_module("switch")
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)
        coordinator.connected = True
        coordinator._handle_message(_message(_output(0x71)))
        coordinator.async_set_output = AsyncMock()
        self.entry.entry_id = "entry-1"
        hass = types.SimpleNamespace(data={"ampaura_purea3": {"entry-1": coordinator}})
        add_entities = Mock()
        await switch.async_setup_entry(hass, self.entry, add_entities)
        ac, dc, usb = add_entities.call_args.args[0]
        self.assertEqual([ac.is_on, dc.is_on, usb.is_on], [True, False, True])
        self.assertTrue(ac.available)
        await dc.async_turn_on()
        coordinator.async_set_output.assert_awaited_once_with(0x0E, True)
        coordinator._output_expired(None)
        self.assertFalse(ac.available)

    async def test_failed_subscribe_removes_connection_listener(self):
        unsubscribe_status = Mock()
        self.mqtt.async_subscribe_connection_status.return_value = unsubscribe_status
        self.mqtt.async_subscribe.side_effect = RuntimeError("subscription failed")
        coordinator = self.module.AmpauraCoordinator(self.hass, self.entry)

        with self.assertRaisesRegex(RuntimeError, "subscription failed"):
            await coordinator.async_start()
        unsubscribe_status.assert_called_once_with()

    async def test_entry_setup_and_unload(self):
        unsubscribe = Mock()
        unsubscribe_status = Mock()
        self.mqtt.async_subscribe.return_value = unsubscribe
        self.mqtt.async_subscribe_connection_status.return_value = unsubscribe_status
        hass = types.SimpleNamespace(
            data={},
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=AsyncMock(),
                async_unload_platforms=AsyncMock(return_value=True),
            ),
        )
        self.entry.entry_id = "entry-1"

        self.assertTrue(await self.integration.async_setup_entry(hass, self.entry))
        self.assertIn("entry-1", hass.data["ampaura_purea3"])
        self.assertTrue(await self.integration.async_unload_entry(hass, self.entry))
        self.assertNotIn("ampaura_purea3", hass.data)
        unsubscribe.assert_called_once_with()
        unsubscribe_status.assert_called_once_with()

    async def test_legacy_entry_is_rejected_with_reconfiguration_message(self):
        self.entry.data = {"address": "00:11:22:33:44:55"}
        with self.assertRaisesRegex(
            sys.modules["homeassistant.exceptions"].ConfigEntryError,
            "removed and re-added",
        ):
            await self.integration.async_setup_entry(self.hass, self.entry)

    async def test_setup_failure_unsubscribes_and_removes_entry(self):
        unsubscribe = Mock()
        unsubscribe_status = Mock()
        self.mqtt.async_subscribe.return_value = unsubscribe
        self.mqtt.async_subscribe_connection_status.return_value = unsubscribe_status
        hass = types.SimpleNamespace(
            data={},
            config_entries=types.SimpleNamespace(
                async_forward_entry_setups=AsyncMock(
                    side_effect=RuntimeError("platform error")
                )
            ),
        )
        self.entry.entry_id = "entry-1"

        with self.assertRaisesRegex(RuntimeError, "platform error"):
            await self.integration.async_setup_entry(hass, self.entry)
        self.assertNotIn("ampaura_purea3", hass.data)
        unsubscribe.assert_called_once_with()
        unsubscribe_status.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
