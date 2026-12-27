"""Charging mode selection."""

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AmpauraCoordinator
from .entity import AmpauraSettingEntity

_MODES = {"fast": 0, "normal": 1}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: AmpauraCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AmpauraChargeMode(coordinator, entry)])


class AmpauraChargeMode(AmpauraSettingEntity, SelectEntity):
    """Expose the reported charging mode."""

    _attr_options = list(_MODES)

    def __init__(self, coordinator: AmpauraCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "charge_mode")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.setting_fresh(0x0E)

    @property
    def current_option(self) -> str | None:
        value = self.coordinator.setting_value(0x0E)
        if value is not None:
            return next((name for name, mode in _MODES.items() if mode == value[0]), None)
        return None

    async def async_select_option(self, option: str) -> None:
        if option not in _MODES:
            raise HomeAssistantError("Unknown charging mode")
        await self.coordinator.async_set_setting(0x0E, lambda _: bytes([_MODES[option]]))
