"""Ambient light control."""

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AmpauraCoordinator
from .entity import AmpauraSettingEntity

_EFFECTS = {
    "Always on": 1,
    "Breathing": 2,
    "Breathing (chroma)": 5,
    "Flashing": 3,
    "SOS": 4,
    "Steady": 1,
    "Colorful breathing": 5,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: AmpauraCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AmpauraAmbientLight(coordinator, entry)])


class AmpauraAmbientLight(AmpauraSettingEntity, LightEntity):
    """Control the five-byte ambient light configuration."""

    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = list(_EFFECTS)

    def __init__(self, coordinator: AmpauraCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "ambient_light")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.setting_fresh(0x10)

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.setting_value(0x10)
        if value is None or value[0] not in (0, *_EFFECTS.values()):
            return None
        return value[0] != 0

    @property
    def brightness(self) -> int | None:
        value = self.coordinator.setting_value(0x10)
        return round(value[1] * 255 / 100) if value and value[1] <= 100 else None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        value = self.coordinator.setting_value(0x10)
        return (value[2], value[3], value[4]) if value else None

    @property
    def effect(self) -> str | None:
        value = self.coordinator.setting_value(0x10)
        if value:
            return next((name for name, mode in _EFFECTS.items() if mode == value[0]), None)
        return None

    async def async_turn_on(self, **kwargs: object) -> None:
        effect = kwargs.get(ATTR_EFFECT)
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        rgb = kwargs.get(ATTR_RGB_COLOR)
        effect_mode = None
        if effect is not None:
            if not isinstance(effect, str) or effect not in _EFFECTS:
                raise HomeAssistantError("Unknown ambient light effect")
            effect_mode = _EFFECTS[effect]
        if brightness is not None and (
            not isinstance(brightness, int) or not 0 <= brightness <= 255
        ):
            raise HomeAssistantError("Invalid ambient light brightness")
        rgb_value = None
        if rgb is not None:
            if (
                not isinstance(rgb, (tuple, list))
                or len(rgb) != 3
                or any(
                    not isinstance(channel, int) or not 0 <= channel <= 255
                    for channel in rgb
                )
            ):
                raise HomeAssistantError("Invalid ambient light color")
            rgb_value = bytes(rgb)

        def update(current: bytes) -> bytes:
            value = bytearray(current)
            if effect_mode is not None:
                value[0] = effect_mode
            elif value[0] not in _EFFECTS.values():
                value[0] = 1
            if isinstance(brightness, int):
                if brightness == 0:
                    value[0] = 0
                else:
                    value[1] = max(1, round(brightness * 100 / 255))
            if rgb_value is not None:
                value[2:5] = rgb_value
            return bytes(value)

        await self.coordinator.async_set_setting(0x10, update)

    async def async_turn_off(self, **kwargs: object) -> None:
        await self.coordinator.async_set_setting(0x10, lambda value: b"\x00" + value[1:])
