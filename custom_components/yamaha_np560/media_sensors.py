"""Tuner and player sensors for the Yamaha NP560."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE

from .api import format_frequency, source_kind
from .coordinator import NetworkPlayerDataUpdateCoordinator
from .entity import NetworkPlayerEntity

_PLAYER_KINDS = frozenset({"netradio", "server", "spotify", "usb", "cd", "airplay"})

_UNITS = {"mhz": "MHz", "khz": "kHz"}


def media_sensors(
    coordinator: NetworkPlayerDataUpdateCoordinator,
) -> list[SensorEntity]:
    """All tuner and player sensors."""
    return [
        TunerFrequency(coordinator),
        DABSignalQuality(coordinator),
        DABBitrate(coordinator),
        DABAudioMode(coordinator),
        DABPlus(coordinator),
        TunerStation(coordinator),
        StationInfo(coordinator),
        DABText(coordinator, "dab_channel_label", "channel"),
        DABText(coordinator, "dab_ensemble", "ensemble"),
        DABText(coordinator, "dab_category", "category"),
        DABText(coordinator, "dab_id", "id"),
        TunerTuned(coordinator),
        PlayerArtist(coordinator),
        PlayerSong(coordinator),
        PlayerPlayTime(coordinator),
    ]


def _format_time(raw_seconds: object) -> str:
    """Format a raw seconds value as H:MM:SS or M:SS."""
    try:
        total = int(float(raw_seconds))  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return "0:00"
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


def _to_int(value: Any) -> int | None:
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class _PlayBase(NetworkPlayerEntity, SensorEntity):
    """Common state helpers; every sensor is None while the player is off."""

    def __init__(
        self, coordinator: NetworkPlayerDataUpdateCoordinator, key: str
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key

    @property
    def _kind(self) -> str:
        return source_kind(self._value("input"))

    @property
    def _play(self) -> dict[str, Any]:
        if self._value("power") != "on":
            return {}
        return self._value("play", {}) or {}

    @property
    def _meta(self) -> dict[str, str]:
        meta: dict[str, str] = self._play.get("meta", {})
        return meta

    @property
    def _tuner_active(self) -> bool:
        return self._value("power") == "on" and self._kind == "tuner"

    @property
    def _dab_active(self) -> bool:
        return self._tuner_active and self._play.get("band") == "DAB"

    @property
    def _player_active(self) -> bool:
        return self._value("power") == "on" and self._kind in _PLAYER_KINDS

    def _dab(self, name: str) -> Any:
        value = self._play.get("dab", {}).get(name)
        return None if value in ("", None) else value


# ---------------------------------------------------------------------------
# Tuner sensors
# ---------------------------------------------------------------------------


class TunerFrequency(_PlayBase):
    """Current tuner frequency as text: FM 98.50 MHz, DAB 174.928 MHz."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_frequency")

    @property
    def native_value(self) -> str | None:
        value = self._play.get("freq_value")
        if not self._tuner_active or value is None:
            return None
        unit = _UNITS.get(str(self._play.get("freq_unit") or "").lower(), "MHz")
        return format_frequency(self._play.get("band"), value, unit, with_band=False)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"band": self._play.get("band"), "frequency": self._play.get("freq_value")}


class TunerStation(_PlayBase):
    """Current radio station name."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_station")

    @property
    def native_value(self) -> str | None:
        return self._meta.get("station") if self._tuner_active else None


class StationInfo(_PlayBase):
    """Scrolling station info text (RDS radio text / DAB DLS)."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_station_info")

    @property
    def native_value(self) -> str | None:
        if not self._tuner_active:
            return None
        meta = self._meta
        text = f"{meta.get('song', '')} {meta.get('description', '')}".strip()
        return text or None


class TunerTuned(_PlayBase):
    """Whether the tuner is locked on to a station."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_tuned")

    @property
    def native_value(self) -> str | None:
        if not self._tuner_active:
            return None
        tuned = self._play.get("tuned")
        return None if tuned is None else ("Yes" if tuned else "No")


# ---------------------------------------------------------------------------
# DAB sensors
# ---------------------------------------------------------------------------


class DABSignalQuality(_PlayBase):
    """DAB signal quality (0-100 %)."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "dab_signal_quality")

    @property
    def native_value(self) -> int | None:
        return _to_int(self._dab("quality")) if self._dab_active else None

    @property
    def icon(self) -> str:
        quality = self.native_value or 0
        if quality <= 33:
            return "mdi:signal-cellular-outline"
        if quality <= 66:
            return "mdi:signal-cellular-2"
        return "mdi:signal-cellular-3"


class DABBitrate(_PlayBase):
    """DAB audio bitrate."""

    _attr_device_class = SensorDeviceClass.DATA_RATE
    _attr_native_unit_of_measurement = "kbit/s"
    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "dab_bitrate")

    @property
    def native_value(self) -> int | None:
        return _to_int(self._dab("bitrate")) if self._dab_active else None


class DABAudioMode(_PlayBase):
    """DAB audio mode (Stereo / Mono)."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "dab_audio_mode")

    @property
    def native_value(self) -> str | None:
        return self._dab("audio_mode") if self._dab_active else None

    @property
    def icon(self) -> str:
        if "stereo" in (self.native_value or "").lower():
            return "mdi:speaker-multiple"
        return "mdi:speaker"


class DABPlus(_PlayBase):
    """Whether the current DAB stream is DAB+."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "dab_plus")

    @property
    def native_value(self) -> str | None:
        if not self._dab_active:
            return None
        plus = self._dab("plus")
        return None if plus is None else ("Yes" if plus else "No")


class DABText(_PlayBase):
    """A plain-text DAB attribute (channel label, ensemble, category, service ID)."""

    def __init__(
        self,
        coordinator: NetworkPlayerDataUpdateCoordinator,
        key: str,
        tag: str,
    ) -> None:
        super().__init__(coordinator, key)
        self._tag = tag

    @property
    def native_value(self) -> str | None:
        return self._dab(self._tag) if self._dab_active else None


# ---------------------------------------------------------------------------
# Player sensors
# ---------------------------------------------------------------------------


class PlayerArtist(_PlayBase):
    """Current track artist."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "player_artist")

    @property
    def native_value(self) -> str | None:
        return self._meta.get("artist") if self._player_active else None


class PlayerSong(_PlayBase):
    """Current track title."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "player_song")

    @property
    def native_value(self) -> str | None:
        return self._meta.get("song") if self._player_active else None


class PlayerPlayTime(_PlayBase):
    """Elapsed play time of the current track."""

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "player_play_time")

    @property
    def native_value(self) -> str | None:
        if not self._player_active or self._kind == "spotify":
            return None  # Spotify: the player always reports 0
        position = self._play.get("position")
        return None if position is None else _format_time(position)
