"""Text platform for the Yamaha NP560: rename the player on the network."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([NetworkNameText(entry.runtime_data)])


class NetworkNameText(NetworkPlayerEntity, TextEntity):
    """The network name ("Rename" on the player's own Web Control page).

    Applying a new name takes the player's web server about 30 seconds; the
    change is shown here right away but is not read back from the device.
    """

    _attr_translation_key = "network_name"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min = 1
    _attr_native_max = 15

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "network_name")

    @property
    def native_value(self) -> str | None:
        value = self._value("network_name")
        return str(value) if value else None

    async def async_set_value(self, value: str) -> None:
        await self.coordinator.async_command(
            self.api.set_network_name(value), network_name=value
        )
