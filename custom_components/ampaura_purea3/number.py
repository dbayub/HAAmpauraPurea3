"""Charging power limit."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AmpauraCoordinator
from .entity import AmpauraSettingEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: AmpauraCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AmpauraChargePower(coordinator, entry)])


class AmpauraChargePower(AmpauraSettingEntity, NumberEntity):
    """Expose the device's maximum charge power setting in watts."""

    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_native_min_value = 0
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: AmpauraCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "charge_power")

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.setting_fresh(0x08)
            and self.coordinator.setting_fresh(0x20)
            and self.coordinator.max_charge_power is not None
        )

    @property
    def native_max_value(self) -> float:
        maximum = self.coordinator.max_charge_power
        return float(maximum) if maximum is not None else 0.0

    @property
    def native_value(self) -> int | None:
        value = self.coordinator.setting_value(0x08)
        return int.from_bytes(value, "little") if value is not None else None

    async def async_set_native_value(self, value: float) -> None:
        if not 0 <= value <= 65535 or value % 1:
            raise HomeAssistantError("Charging power must be a whole number of watts")
        await self.coordinator.async_set_charge_power(int(value))
