"""Number platform for the Yamaha NP560."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import EQ_BANDS, format_frequency, source_kind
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
            *(EqualizerNumber(coordinator, band) for band in EQ_BANDS),
            DimmerNumber(coordinator),
            BalanceNumber(coordinator),
            VolumeNumber(coordinator),
            AlarmVolumeNumber(coordinator),
            FMFrequencyNumber(coordinator),
        ]
    )


def _volume_icon(percent: float | None, muted: bool = False) -> str:
    if muted or not percent:
        return "mdi:volume-mute"
    if percent < 34:
        return "mdi:volume-low"
    if percent < 67:
        return "mdi:volume-medium"
    return "mdi:volume-high"


class RangedNumber(PowerRequiredMixin,NetworkPlayerEntity, NumberEntity):
    """Slider whose limits come from the device."""

    _attr_mode = NumberMode.SLIDER
    _range_name: str
    _range_default: tuple[int, int, int]

    @property
    def native_min_value(self) -> float:
        return self.coordinator.get_range(self._range_name, self._range_default)[0]

    @property
    def native_max_value(self) -> float:
        return self.coordinator.get_range(self._range_name, self._range_default)[1]

    @property
    def native_step(self) -> float:
        return self.coordinator.get_range(self._range_name, self._range_default)[2]


class EqualizerNumber(RangedNumber):
    _attr_entity_category = EntityCategory.CONFIG
    _range_name = "equalizer"
    _range_default = (-10, 10, 1)

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator, band: str) -> None:
        super().__init__(coordinator, f"eq_{band}")
        self._band = band
        self._attr_translation_key = f"eq_{band}"

    @property
    def native_value(self) -> float | None:
        value: float | None = self._value(f"eq_{self._band}")
        return value

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_command(
            self.api.set_equalizer(self._band, int(value)),
            refresh="sound",
            delay=1.0,
            **{f"eq_{self._band}": int(value)},
        )


class BalanceNumber(RangedNumber):
    _attr_translation_key = "balance"
    _attr_entity_category = EntityCategory.CONFIG
    _range_name = "balance"
    _range_default = (-10, 10, 1)

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "balance")

    @property
    def native_value(self) -> float | None:
        value: float | None = self._value("balance")
        return value

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_command(
            self.api.set_balance(int(value)), refresh="sound", delay=1.0, balance=int(value)
        )


class DimmerNumber(RangedNumber):
    """Display dimmer. The device value is inverted so that a higher number is brighter."""

    _attr_translation_key = "dimmer"
    _attr_entity_category = EntityCategory.CONFIG
    _range_name = "dimmer"
    _range_default = (1, 3, 1)

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "dimmer")

    def _invert(self, value: int) -> int:
        low, high, _ = self.coordinator.get_range(self._range_name, self._range_default)
        return high + low - value

    @property
    def native_value(self) -> float | None:
        value = self._value("dimmer")
        return None if value is None else self._invert(value)

    async def async_set_native_value(self, value: float) -> None:
        device_value = self._invert(int(value))
        await self.coordinator.async_command(
            self.api.set_dimmer(device_value),
            refresh="sound",
            delay=1.0,
            dimmer=device_value,
        )


class VolumeNumber(PowerRequiredMixin, NetworkPlayerEntity, NumberEntity):
    """Volume as percentage. Disabled by default; the media player covers it."""

    _attr_entity_registry_enabled_default = False

    _attr_translation_key = "volume"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "volume")

    @property
    def native_value(self) -> float | None:
        volume: float | None = self._value("volume")
        if volume is None:
            return None
        return round(volume / self.coordinator.volume_max * 100)

    @property
    def icon(self) -> str:
        return _volume_icon(self.native_value, self._value("mute") == "on")

    async def async_set_native_value(self, value: float) -> None:
        device_value = round(value / 100 * self.coordinator.volume_max)
        await self.coordinator.async_command(
            self.api.set_volume(device_value),
            refresh="basic",
            volume=device_value,
        )


class AlarmVolumeNumber(StandbyLockedMixin, NetworkPlayerEntity, NumberEntity):
    """Volume of the alarm timer, as percentage."""

    _attr_translation_key = "alarm_volume"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "alarm_volume")

    @property
    def native_value(self) -> float | None:
        volume: float | None = self._value("timer_volume")
        if volume is None:
            return None
        return round(volume / self.coordinator.volume_max * 100)

    @property
    def icon(self) -> str:
        return _volume_icon(self.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self._require_power()
        await self.coordinator.async_set_alarm(
            volume=round(value / 100 * self.coordinator.volume_max)
        )


class FMFrequencyNumber(PowerRequiredMixin, NetworkPlayerEntity, NumberEntity):
    """Slider to tune the FM band; limits come from the tuner config."""

    _attr_translation_key = "fm_frequency"
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "MHz"
    _attr_device_class = NumberDeviceClass.FREQUENCY
    _attr_native_min_value = 87.5
    _attr_native_max_value = 108.0
    _attr_native_step = 0.05

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "fm_frequency")

    @property
    def _fm_range(self) -> dict[str, float]:
        fm_range: dict[str, float] = (self._value("tuner_config") or {}).get("fm_range") or {}
        return fm_range

    @property
    def native_min_value(self) -> float:
        return float(self._fm_range.get("min", 87.5))

    @property
    def native_max_value(self) -> float:
        return float(self._fm_range.get("max", 108.0))

    @property
    def native_step(self) -> float:
        return float(self._fm_range.get("step", 0.05))

    @property
    def _fm_active(self) -> bool:
        play = self._value("play") or {}
        return source_kind(self._value("input")) == "tuner" and play.get("band") == "FM"

    @property
    def available(self) -> bool:
        return super().available and self._fm_active

    @property
    def native_value(self) -> float | None:
        if not self._fm_active:
            return None
        return (self._value("play") or {}).get("freq_value")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_command(
            self.api.set_tuner_fm_frequency(f"{value:.2f}"),
            refresh="play",
            delay=1.0,
            **{
                "play.freq_value": round(value, 2),
                "play.frequency": format_frequency("FM", value),
            },
        )
