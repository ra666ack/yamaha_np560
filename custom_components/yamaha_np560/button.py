"""Button platform for the Yamaha NP560."""

from __future__ import annotations

import asyncio

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, REMOTE_KEYS, remote_code, remote_label
from .api import source_kind
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity, PowerRequiredMixin, remote_device_info

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            ClockUpdateButton(coordinator),
            CdTrayButton(coordinator),
            VolumePlusButton(coordinator),
            VolumeMinusButton(coordinator),
            TunerSearchDownButton(coordinator),
            TunerSearchUpButton(coordinator),
            *(PlayerControlButton(coordinator, *spec) for spec in _PLAYER_BUTTONS),
            *(RemoteKeyButton(coordinator, key) for key in REMOTE_KEYS),
        ]
    )


class ClockUpdateButton(PowerRequiredMixin,NetworkPlayerEntity, ButtonEntity):
    """Sync the device clock with Home Assistant."""

    _attr_translation_key = "clock_update"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "clock_update")

    async def async_press(self) -> None:
        if self._value("power") == "standby":
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="power_on_for_clock",
            )
        await self.coordinator.async_command(self.api.set_clock(dt_util.now()))


class CdTrayButton(NetworkPlayerEntity, ButtonEntity):
    _attr_translation_key = "cd_tray"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "cd_tray")

    async def async_press(self) -> None:
        await self.coordinator.async_command(self.api.toggle_cd_tray())


class _VolumeStepButton(PowerRequiredMixin, NetworkPlayerEntity, ButtonEntity):
    """Volume step."""

    _direction: int

    async def async_press(self) -> None:
        await self.coordinator.async_change_volume(self._direction)


class VolumePlusButton(_VolumeStepButton):
    _attr_translation_key = "volume_plus"
    _direction = 1

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "vol_plus")


class VolumeMinusButton(_VolumeStepButton):
    _attr_translation_key = "volume_minus"
    _direction = -1

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "vol_minus")


class _TunerSearchButton(PowerRequiredMixin, NetworkPlayerEntity, ButtonEntity):
    """Seek the next / previous station (FM) or service (DAB)."""

    _direction: str

    @property
    def available(self) -> bool:
        play = self._value("play") or {}
        return (
            super().available
            and source_kind(self._value("input")) == "tuner"
            and play.get("band") in ("FM", "DAB")
        )

    async def async_press(self) -> None:
        band = str((self._value("play") or {}).get("band") or "")
        await self.coordinator.async_command(
            self.api.set_tuner_search(band, self._direction), refresh="play", delay=2.0
        )


class TunerSearchDownButton(_TunerSearchButton):
    _attr_translation_key = "tuner_search_down"
    _direction = "Auto Down"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_search_down")


class TunerSearchUpButton(_TunerSearchButton):
    _attr_translation_key = "tuner_search_up"
    _direction = "Auto Up"

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "tuner_search_up")


# key, Playback command
_PLAYER_BUTTONS = (
    ("player_play", "Play"),
    ("player_pause", "Pause"),
    ("player_stop", "Stop"),
    ("player_previous", "Prev"),
    ("player_next", "Next"),
    ("player_rewind", "Fast_Reverse"),
    ("player_forward", "Fast_Forward"),
)
_PLAYER_SOURCES = frozenset({"netradio", "server", "spotify", "usb", "cd", "airplay"})
# On the tuner the transport buttons scan and step presets:
# Fast Forward / Rewind -> scan up / down, Next / Previous -> preset up / down.
_TUNER_ACTIONS = {
    "Fast_Forward": ("scan", "Auto Up"),
    "Fast_Reverse": ("scan", "Auto Down"),
    "Next": ("preset", "1"),
    "Prev": ("preset", "-1"),
}
SKIM_SECONDS = 3  # how long a rewind / fast-forward press scans


class PlayerControlButton(PowerRequiredMixin, NetworkPlayerEntity, ButtonEntity):
    """Transport control of the active player source."""

    def __init__(
        self,
        coordinator: NetworkPlayerDataUpdateCoordinator,
        key: str,
        command: str,
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._command = command

    @property
    def available(self) -> bool:
        kind = source_kind(self._value("input"))
        if kind == "tuner":
            # Tuner: scan and preset buttons only.
            return super().available and self._command in _TUNER_ACTIONS
        return super().available and kind in _PLAYER_SOURCES

    async def _send(self) -> None:
        if source_kind(self._value("input")) == "tuner":
            action, value = _TUNER_ACTIONS[self._command]
            if action == "scan":
                await self.coordinator.async_tuner_scan(value)
            else:
                await self.coordinator.async_step_preset(int(value))
            return
        if self._command.startswith("Fast_"):
            # Start/End pair: scan for a few seconds, then resume normal playback.
            await self.api.player_control(f"{self._command}_Start")
            await asyncio.sleep(SKIM_SECONDS)
            await self.api.player_control(f"{self._command}_End")
        else:
            await self.api.player_control(self._command)

    async def async_press(self) -> None:
        if source_kind(self._value("input")) == "tuner":
            await self._send()  # the coordinator commands refresh themselves
            return
        await self.coordinator.async_command(self._send(), refresh="play", delay=1.0)


class RemoteKeyButton(NetworkPlayerEntity, ButtonEntity):
    """One key of the player's remote control (grouped in the "Remote control" device)."""

    _attr_translation_key = "remote_key"

    def __init__(
        self, coordinator: NetworkPlayerDataUpdateCoordinator, key: str
    ) -> None:
        super().__init__(coordinator, f"remote_key_{key}")
        self._attr_device_info = remote_device_info(coordinator)
        self._attr_translation_placeholders = {"key": remote_label(key)}
        self._code = remote_code(key) or ""

    async def async_press(self) -> None:
        await self.coordinator.async_command(
            self.api.send_remote_signal(self._code), refresh="basic"
        )
