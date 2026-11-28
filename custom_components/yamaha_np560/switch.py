"""Switch platform for the Yamaha NP560."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import source_kind
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity, PowerRequiredMixin, StandbyLockedMixin

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [PowerSwitch(coordinator), MuteSwitch(coordinator), EnhancerSwitch(coordinator), AlarmSwitch(coordinator),
         ShuffleSwitch(coordinator), AutoClockSwitch(coordinator)]
    )


class PowerSwitch(NetworkPlayerEntity, SwitchEntity):
    """Disabled by default; the media player covers power."""

    _attr_entity_registry_enabled_default = False

    _attr_translation_key = "power"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "power_toggle")

    @property
    def is_on(self) -> bool | None:
        power = self._value("power")
        return None if power is None else power == "on"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_power(True), refresh="basic", delay=3.0, power="on"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_power(False), refresh="basic", delay=3.0, power="standby"
        )


class MuteSwitch(PowerRequiredMixin,NetworkPlayerEntity, SwitchEntity):
    """Disabled by default; the media player covers mute."""

    _attr_entity_registry_enabled_default = False

    _attr_translation_key = "mute"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "mute_switch")

    @property
    def is_on(self) -> bool | None:
        mute = self._value("mute")
        return None if mute is None else mute == "on"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_mute(True), refresh="basic", mute="on"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_mute(False), refresh="basic", mute="off"
        )


class EnhancerSwitch(PowerRequiredMixin, NetworkPlayerEntity, SwitchEntity):
    _attr_translation_key = "enhancer"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "enhancer")

    @property
    def is_on(self) -> bool | None:
        enhancer = self._value("enhancer")
        return None if enhancer is None else enhancer == "on"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_enhancer(True), refresh="sound", delay=1.0, enhancer="on"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_enhancer(False), refresh="sound", delay=1.0, enhancer="off"
        )


class AlarmSwitch(StandbyLockedMixin, NetworkPlayerEntity, SwitchEntity):
    _attr_translation_key = "alarm"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "alarm_switch")

    @property
    def is_on(self) -> bool | None:
        mode = self._value("timer_mode")
        return None if mode is None else mode == "on"

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._require_power()
        await self.coordinator.async_command(
            self.api.set_alarm_mode(True), refresh="timer", delay=1.0, timer_mode="on"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._require_power()
        await self.coordinator.async_command(
            self.api.set_alarm_mode(False), refresh="timer", delay=1.0, timer_mode="off"
        )


class ShuffleSwitch(PowerRequiredMixin, NetworkPlayerEntity, SwitchEntity):
    """Shuffle of the active player source (the device only offers a toggle)."""

    _attr_translation_key = "shuffle"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "shuffle")

    @property
    def available(self) -> bool:
        return super().available and (self._value("play") or {}).get("shuffle") is not None

    @property
    def is_on(self) -> bool | None:
        return (self._value("play") or {}).get("shuffle")

    async def _set(self, state: bool) -> None:
        if state != self.is_on:
            await self.coordinator.async_command(
                self.api.set_shuffle(),
                refresh="play",
                delay=1.0,
                **{"play.shuffle": state},
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


class AutoClockSwitch(NetworkPlayerEntity, SwitchEntity, RestoreEntity):
    """Set the device clock from Home Assistant whenever the player is switched on."""

    _attr_translation_key = "auto_clock"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "auto_clock")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self.coordinator.auto_clock = last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.coordinator.auto_clock

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.auto_clock = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.auto_clock = False
        self.async_write_ha_state()
