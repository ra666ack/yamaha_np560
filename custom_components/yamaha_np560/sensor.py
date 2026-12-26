"""Sensor platform for the Yamaha NP560."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity
from .media_sensors import media_sensors

PARALLEL_UPDATES = 0

# What the player reports about itself; the key is also the translation key.
DIAGNOSTIC_KEYS = (
    "model_name",
    "firmware_version",
    "serial_number",
    "network_name",
    "ip_address",
    "subnet_mask",
    "default_gateway",
    "dns_server_1",
    "dns_server_2",
    "mac_address",
    "dhcp",
    "udn",
    "upc",
    "destination",
    "mac_filter_mode",
    "mac_filter_addresses",
)


class DiagnosticSensor(NetworkPlayerEntity, SensorEntity):
    """One read-only value the player reports about itself."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._key = key

    @property
    def native_value(self) -> str | None:
        value = self._value(self._key)
        return str(value) if value else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *media_sensors(coordinator),
            *(DiagnosticSensor(coordinator, key) for key in DIAGNOSTIC_KEYS),
        ]
    )
