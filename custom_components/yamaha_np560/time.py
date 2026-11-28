"""Time platform for the Yamaha NP560 (alarm time)."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity, PowerRequiredMixin, StandbyLockedMixin

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([AlarmTime(entry.runtime_data)])


class AlarmTime(StandbyLockedMixin, NetworkPlayerEntity, TimeEntity):
    """Start time of the alarm timer."""

    _attr_translation_key = "alarm_time"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "alarm_time")

    @property
    def native_value(self) -> time | None:
        raw = self._value("timer_start")
        if not raw:
            return None
        try:
            hour, minute = (int(part) for part in raw.split(":")[:2])
            return time(hour, minute)
        except ValueError:
            return None

    async def async_set_value(self, value: time) -> None:
        self._require_power()
        await self.coordinator.async_set_alarm(start=value.strftime("%H:%M"))
