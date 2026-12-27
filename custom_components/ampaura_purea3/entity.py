"""Shared entity identity for station settings."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_DEVICE_ID, CONF_TOPIC_GROUP, DOMAIN
from .coordinator import AmpauraCoordinator


class AmpauraSettingEntity(CoordinatorEntity[AmpauraCoordinator]):
    """A setting associated with the station."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: AmpauraCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._device_id = f"{entry.data[CONF_TOPIC_GROUP]}/{entry.data[CONF_DEVICE_ID]}"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            manufacturer="Ampaura",
            model="Purea 3",
            name=self.coordinator.name,
            serial_number=self.coordinator.data.serial,
        )
