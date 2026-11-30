"""Binary sensor platform for the Yamaha NP560 (firmware update)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

try:  # newer Home Assistant versions
    from homeassistant.components.binary_sensor.const import (  # type: ignore[import-not-found,unused-ignore]
        BinarySensorDeviceClass,
    )
except ImportError:  # older versions export it from the package itself
    from homeassistant.components.binary_sensor import (  # type: ignore[attr-defined,unused-ignore]
        BinarySensorDeviceClass,
    )

from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([FirmwareUpdateAvailable(entry.runtime_data)])


class FirmwareUpdateAvailable(NetworkPlayerEntity, BinarySensorEntity):
    """On when the player reports a newer firmware. Checked once at start-up."""

    _attr_translation_key = "firmware_update"
    _attr_device_class = BinarySensorDeviceClass.UPDATE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "firmware_update")

    @property
    def available(self) -> bool:
        # The status is read once and kept, so it also shows while in standby.
        return self.coordinator.last_update_success and self._value("firmware_update") is not None

    @property
    def is_on(self) -> bool | None:
        available: bool | None = self._value("firmware_update_available")
        return available

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"status": self._value("firmware_update")}
