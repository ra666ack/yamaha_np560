"""Select platform for the Yamaha NP560."""

from __future__ import annotations

import re
from typing import Any

import asyncio

from homeassistant.components.select import SelectEntity
from homeassistant.components import persistent_notification
from homeassistant.exceptions import HomeAssistantError
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .api import source_kind, source_tag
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
        [
            StandbyModeSelect(coordinator),
            AutoPowerOffSelect(coordinator),
            SleepTimerSelect(coordinator),
            AlarmRepeatSelect(coordinator),
            TunerBandSelect(coordinator),
            InputSelect(coordinator),
            TunerPresetSelect(coordinator),
            RepeatSelect(coordinator),
        ]
    )


class StandbyModeSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    _attr_translation_key = "standby_mode"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = ["Normal", "Eco"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "standby_mode")

    @property
    def current_option(self) -> str | None:
        mode = self._value("standby_mode")
        return (
            mode.capitalize()
            if mode and mode.capitalize() in self._attr_options
            else None
        )

    async def async_select_option(self, option: str) -> None:
        previous = self.current_option
        await self.coordinator.async_command(
            self.api.set_standby_mode(option),
            refresh="settings",
            delay=1.0,
            standby_mode=option.lower(),
        )
        notification_id = f"{self.coordinator.config_entry.entry_id}_eco_standby"
        if option == "Eco" and previous != "Eco":
            persistent_notification.async_create(
                self.hass,
                "Eco standby is active: network wake-up is deactivated by the Network Player.",
                title="Yamaha NP560",
                notification_id=notification_id,
            )
        elif option != "Eco":
            persistent_notification.async_dismiss(self.hass, notification_id)


class AutoPowerOffSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    """Auto Power Off timer."""

    _attr_translation_key = "auto_power_off"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = ["Off", "2 h", "4 h", "8 h", "12 h"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "auto_power_off")

    @property
    def available(self) -> bool:
        return super().available and self._value("auto_power_off") is not None

    @property
    def current_option(self) -> str | None:
        value = self._value("auto_power_off")
        return value if value in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_command(
            self.api.set_auto_power_off(option),
            refresh="settings",
            delay=1.0,
            auto_power_off=option,
        )


class SleepTimerSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    _attr_translation_key = "sleep_timer"
    _attr_options = ["Off", "30 min", "60 min", "90 min", "120 min"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "sleep_timer")

    @property
    def current_option(self) -> str | None:
        sleep = self._value("sleep")
        by_lower = {option.lower(): option for option in self._attr_options}
        return by_lower.get(sleep) if sleep else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_command(
            self.api.set_sleep_timer(option), refresh="basic", sleep=option.lower()
        )


class AlarmRepeatSelect(StandbyLockedMixin, NetworkPlayerEntity, SelectEntity):
    _attr_translation_key = "alarm_repeat"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = ["One Time", "Every Day"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "alarm_repeat")

    @property
    def current_option(self) -> str | None:
        repeat = self._value("timer_repeat")
        if repeat is None:
            return None
        return "One Time" if repeat == "once" else "Every Day"

    async def async_select_option(self, option: str) -> None:
        self._require_power()
        await self.coordinator.async_set_alarm(
            repeat="every" if option == "Every Day" else "once"
        )


class TunerBandSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    """Switch the tuner between FM and DAB."""

    _attr_translation_key = "tuner_band"
    _attr_options = ["FM", "DAB"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_band")

    @property
    def available(self) -> bool:
        return super().available and source_kind(self._value("input")) == "tuner"

    @property
    def current_option(self) -> str | None:
        band = (self._value("play") or {}).get("band")
        return band if band in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_command(
            self.api.set_tuner_band(option),
            refresh="play",
            delay=1.5,
            **{"play.band": option},
        )


class InputSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    """Input selector. The tuner is split into 'Tuner FM' and 'Tuner DAB'."""

    _attr_translation_key = "input"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "input_select")

    @property
    def options(self) -> list[str]:
        return list(self.coordinator.input_entries())

    @property
    def current_option(self) -> str | None:
        return self.coordinator.current_input_label()

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_select_input(option)


EMPTY_PRESET_LABEL = "(empty)"


class TunerPresetSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    """Preset slots of the active band; empty slots are offered as \"(empty)\"."""

    _attr_translation_key = "tuner_preset"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_preset")

    @property
    def _band(self) -> str | None:
        return (self._value("play") or {}).get("band")

    def _stored(self) -> dict[int, str]:
        stored: dict[int, str] = (self._value("tuner_presets") or {}).get(
            self._band or "", {}
        )
        return stored

    def _slots(self) -> int:
        slots: int = (self._value("tuner_preset_slots") or {}).get(self._band or "", 0)
        return max(slots, max(self._stored(), default=0))

    @property
    def available(self) -> bool:
        return (
            super().available
            and source_kind(self._value("input")) == "tuner"
            and self._slots() > 0
        )

    def _option(self, number: int) -> str:
        return f"{number}: {self._stored().get(number, EMPTY_PRESET_LABEL)}"

    @property
    def options(self) -> list[str]:
        """Every slot the player has, empty ones included."""
        return [self._option(n) for n in range(1, self._slots() + 1)]

    @property
    def current_option(self) -> str | None:
        try:
            number = int(str((self._value("play") or {}).get("preset")))
        except ValueError:
            return None
        if not 1 <= number <= self._slots():
            return None
        tuned = (self._value("play") or {}).get("freq_value")
        wanted = self._label_frequency(number)
        if self._band == "FM" and tuned is not None and wanted is not None:
            if abs(wanted - float(tuned)) > 0.011:
                return None  # tuned away from the preset: it can be selected again
        if self._band == "DAB":
            stored = (self._value("tuner_preset_ids") or {}).get("DAB", {}).get(number)
            play = self._value("play") or {}
            tuned_id = play.get("preset_id") or (play.get("dab") or {}).get("id")
            if stored and tuned_id and stored != tuned_id:
                return None  # another station of the channel is tuned
        return self._option(number)

    def _label_frequency(self, number: int) -> float | None:
        """Frequency (MHz) in the label of an FM preset, if it shows one."""
        match = re.search(r"\d+\.\d+", self._stored().get(number, ""))
        return float(match.group()) if match else None

    async def async_select_option(self, option: str) -> None:
        if option.split(":", 1)[-1].strip() == EMPTY_PRESET_LABEL:
            return  # an empty slot holds no station: nothing to tune
        try:
            number = int(option.split(":", 1)[0])
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_preset",
                translation_placeholders={"preset": option},
            ) from err
        optimistic: dict[str, Any] = {"play.preset": str(number)}
        if self._band == "FM" and (mhz := self._label_frequency(number)) is not None:
            optimistic["play.freq_value"] = mhz  # keeps the preset shown as selected
        if self._band == "DAB" and (
            stored := (self._value("tuner_preset_ids") or {}).get("DAB", {}).get(number)
        ):
            optimistic["play.preset_id"] = stored  # shown as selected until it is tuned
        await self.coordinator.async_command(
            self.api.set_tuner_preset(number, self._band or "FM"),
            refresh="play",
            delay=1.0,
            **optimistic,
        )


class RepeatSelect(PowerRequiredMixin, NetworkPlayerEntity, SelectEntity):
    """Repeat mode of the active player source (the device only toggles)."""

    _attr_translation_key = "repeat"
    _attr_options = ["off", "one", "all"]

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "repeat")

    @property
    def available(self) -> bool:
        return super().available and self.current_option is not None

    @property
    def current_option(self) -> str | None:
        repeat = (self._value("play") or {}).get("repeat")
        return repeat if repeat in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        if option == self.current_option:
            return
        tag = source_tag(self._value("input") or "")
        await self.coordinator.async_command(
            self.api.async_set_repeat_mode(tag, option),
            refresh="play",
            delay=0.5,
            **{"play.repeat": option},
        )
