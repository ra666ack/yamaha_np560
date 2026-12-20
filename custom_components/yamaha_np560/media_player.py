"""Media player platform for the Yamaha NP560."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

import voluptuous as vol
from homeassistant.components.media_player import MediaPlayerEntity
from homeassistant.components.media_player.browse_media import BrowseMedia
from homeassistant.components.media_player.const import (
    MediaClass,
    MediaPlayerEntityFeature as Feature,
    MediaPlayerState,
    MediaType,
    RepeatMode,
)
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback

try:  # newer Home Assistant
    from homeassistant.components.media_player.const import (  # type: ignore[attr-defined,unused-ignore]
        MediaPlayerDeviceClass,
    )
except ImportError:  # older Home Assistant keeps it in the package itself
    from homeassistant.components.media_player import (  # type: ignore[attr-defined,no-redef,unused-ignore]
        MediaPlayerDeviceClass,
    )

from .api import source_kind, source_tag
from .artwork import DEFAULT_KEY, default_image, make_square
from .browse import NetworkPlayerBrowser
from .const import (
    DOMAIN,
    PLAYBACK_NEXT,
    PLAYBACK_PREVIOUS,
    REMOTE_KEYS,
    remote_code,
)
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

SERVICE_SEND_REMOTE_KEYS = "send_remote_keys"


def _remote_key(value: Any) -> str:
    """Validate a remote control key name (case, spaces and hyphens do not matter)."""
    name = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    if name not in REMOTE_KEYS:
        raise vol.Invalid(f"Unknown remote control key: {value}")
    return name

_BASE = (
    Feature.TURN_ON
    | Feature.TURN_OFF
    | Feature.VOLUME_SET
    | Feature.VOLUME_STEP
    | Feature.VOLUME_MUTE
    | Feature.SELECT_SOURCE
)
_TRANSPORT = (
    Feature.PLAY
    | Feature.PAUSE
    | Feature.STOP
    | Feature.NEXT_TRACK
    | Feature.PREVIOUS_TRACK
    | Feature.SHUFFLE_SET
    | Feature.REPEAT_SET
)
_BROWSE = Feature.PLAY_MEDIA | Feature.BROWSE_MEDIA
FEATURES_BY_KIND = {
    "tuner": _BASE
    | Feature.PLAY_MEDIA
    | Feature.BROWSE_MEDIA
    | Feature.NEXT_TRACK
    | Feature.PREVIOUS_TRACK,
    "netradio": _BASE | _BROWSE,
    "server": _BASE | _TRANSPORT | _BROWSE,
    "usb": _BASE | _TRANSPORT | _BROWSE,
    # Spotify and AirPlay have no shuffle / repeat on the player
    "spotify": _BASE | _TRANSPORT & ~(Feature.SHUFFLE_SET | Feature.REPEAT_SET),
    "cd": _BASE | _TRANSPORT,
    # AirPlay has no shuffle / repeat on the player
    "airplay": _BASE | _TRANSPORT & ~(Feature.SHUFFLE_SET | Feature.REPEAT_SET),
}

_REPEAT_MODES = {"off": RepeatMode.OFF, "one": RepeatMode.ONE, "all": RepeatMode.ALL}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([NetworkPlayerMediaPlayer(entry.runtime_data)])

    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_SEND_REMOTE_KEYS,
        {
            vol.Required("keys"): vol.All(cv.ensure_list, [_remote_key]),
            vol.Optional("repeat", default=1): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=20)
            ),
            vol.Optional("delay", default=0.4): vol.All(
                vol.Coerce(float), vol.Range(min=0, max=10)
            ),
        },
        "async_send_remote_keys",
    )


class NetworkPlayerMediaPlayer(NetworkPlayerEntity, MediaPlayerEntity):
    """Yamaha network player."""

    _attr_name = None  # use the device name
    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    # Images are proxied by Home Assistant so fallbacks can be applied.
    _attr_media_image_remotely_accessible = False

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "media_player")
        self._browser = NetworkPlayerBrowser(coordinator)

    # ------------------------------------------------------------- helpers

    @property
    def _kind(self) -> str:
        return source_kind(self._value("input"))

    @property
    def _play(self) -> dict[str, Any]:
        play: dict[str, Any] = self._value("play", {})
        return play

    # --------------------------------------------------------------- state

    @property
    def supported_features(self) -> Feature:
        return FEATURES_BY_KIND.get(self._kind, _BASE)

    @property
    def state(self) -> MediaPlayerState | None:
        power = self._value("power")
        if power is None:
            return None
        if power != "on":
            return MediaPlayerState.OFF
        return {
            "play": MediaPlayerState.PLAYING,
            "pause": MediaPlayerState.PAUSED,
            "stop": MediaPlayerState.IDLE,
        }.get(str(self._play.get("playback")), MediaPlayerState.ON)

    @property
    def volume_level(self) -> float | None:
        volume: float | None = self._value("volume")
        if volume is None:
            return None
        # Whole percent only, so the slider never shows decimals.
        return min(100, round(volume / self.coordinator.volume_max * 100)) / 100

    @property
    def is_volume_muted(self) -> bool | None:
        mute = self._value("mute")
        return None if mute is None else mute == "on"

    @property
    def source_list(self) -> list[str]:
        return list(self.coordinator.input_entries())

    @property
    def source(self) -> str | None:
        return self.coordinator.current_input_label() or self._value("input")

    # --------------------------------------------------------------- media

    @property
    def media_content_type(self) -> MediaType | str | None:
        # Home Assistant's cards only show the artist line for music
        if self._kind in ("tuner", "server", "spotify", "usb", "cd", "airplay"):
            return MediaType.MUSIC
        return MediaType.CHANNEL if self._kind == "netradio" else None

    @property
    def media_channel(self) -> str | None:
        """Tuner / net radio: the station name."""
        if self._kind in ("tuner", "netradio"):
            station: str | None = self._play.get("meta", {}).get("station")
            return station
        return None

    @property
    def media_title(self) -> str | None:
        """Tuner: the station info (RDS radio text / DAB DLS)."""
        meta = self._play.get("meta", {})
        if self._kind == "tuner":
            return (
                meta.get("song")
                or meta.get("description")
                or meta.get("station")
                or self._play.get("frequency")
            )
        if title := meta.get("song") or self._play.get("frequency"):
            return str(title)
        if self._kind == "netradio":
            station: str | None = meta.get("station")
            return station
        if self._kind == "cd":
            track, total = self._play.get("track"), self._play.get("total_tracks")
            if track:
                return f"Track {track}" + (f" / {total}" if total else "")
        # Sources without track info (AUX, digital in): show the input name.
        return self.source if self._kind in ("cd", "other") else None

    def _tuner_info(self, with_preset: bool = True) -> str | None:
        """Band, frequency and preset (e.g. 'FM 98.50 MHz • #3')."""
        parts = [self._play.get("frequency") or self._play.get("band")]
        if with_preset and (preset := self._play.get("preset")):
            parts.append(f"#{preset}")
        return " • ".join(p for p in parts if p) or None

    @property
    def media_artist(self) -> str | None:
        """Tuner: the radio station (falls back to the frequency line)."""
        if self._kind == "tuner":
            station: str | None = self._play.get("meta", {}).get("station")
            return station or self._tuner_info(with_preset=False)
        artist: str | None = self._play.get("meta", {}).get("artist")
        return artist

    @property
    def media_album_name(self) -> str | None:
        """Tuner: band, frequency and preset. Net radio: the station name."""
        if self._kind == "tuner":
            return self._tuner_info()
        meta = self._play.get("meta", {})
        album: str | None = (
            meta.get("station") or meta.get("album")
            if self._kind == "netradio"
            else meta.get("album")
        )
        return album

    @property
    def media_track(self) -> int | None:
        return self._play.get("track") or None if self._kind in ("cd", "usb", "server") else None

    @property
    def media_duration(self) -> int | None:
        """Track length in seconds (none for radio streams and Spotify)."""
        if self._kind in ("tuner", "netradio", "spotify"):
            return None
        duration = self._play.get("duration")
        return duration if duration else None

    @property
    def media_position(self) -> int | None:
        """Elapsed time; the player always reports 0 for Spotify, so none is shown."""
        return None if self._kind == "spotify" else self._play.get("position")

    @property
    def media_position_updated_at(self) -> datetime | None:
        return self._play.get("updated_at") if self.media_position is not None else None

    def _art_candidates(self) -> list[str]:
        """Image URLs in order of preference; the bundled default comes last."""
        play = self._play
        urls = [play.get("art_url"), play.get("cover_url")]
        return [u for i, u in enumerate(urls) if u and u not in urls[:i]]

    @property
    def media_image_url(self) -> str | None:
        """Identity of the picture (drives the cache hash); fetched in async_get_media_image."""
        if self._value("power") != "on":
            return None
        candidates = self._art_candidates()
        return candidates[0] if candidates else DEFAULT_KEY

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        art = self.coordinator.artwork
        for url in self._art_candidates():
            if image := await art.async_fetch_image(url):
                _LOGGER.debug("Media image from %s", url)
                square = await self.hass.async_add_executor_job(make_square, image[0])
                return square or image
        _LOGGER.debug("No artwork reachable, using the default picture")
        return await self.hass.async_add_executor_job(default_image)

    @property
    def shuffle(self) -> bool | None:
        return self._play.get("shuffle")

    @property
    def repeat(self) -> RepeatMode | None:
        return _REPEAT_MODES.get(self._play.get("repeat") or "")

    # ------------------------------------------------------------ commands

    async def async_turn_on(self) -> None:
        await self.coordinator.async_command(
            self.api.set_power(True), refresh="basic", delay=3.0, power="on"
        )

    async def async_send_remote_keys(
        self, keys: list[str], repeat: int, delay: float
    ) -> None:
        """Send keys of the player's own remote control, ``repeat`` times."""
        for index, key in enumerate(keys * repeat):
            if index:
                await asyncio.sleep(delay)
            await self.coordinator.async_command(
                self.api.send_remote_signal(remote_code(key) or "")
            )
        # A key can change anything (volume, input, display): read the state back.
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self) -> None:
        await self.coordinator.async_command(
            self.api.set_power(False), refresh="basic", delay=3.0, power="standby"
        )

    async def async_set_volume_level(self, volume: float) -> None:
        device_value = round(volume * self.coordinator.volume_max)
        await self.coordinator.async_set_volume(device_value)

    async def async_volume_up(self) -> None:
        await self.coordinator.async_change_volume(1)

    async def async_volume_down(self) -> None:
        await self.coordinator.async_change_volume(-1)

    async def async_mute_volume(self, mute: bool) -> None:
        await self.coordinator.async_command(
            self.api.set_mute(mute), refresh="basic", mute="on" if mute else "off"
        )

    async def async_select_source(self, source: str) -> None:
        await self.coordinator.async_select_input(source)

    async def _transport(self, command: str) -> None:
        input_id = self._value("input")
        if not input_id:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_active_source",
            )
        await self.coordinator.async_command(
            self.api.set_playback(source_tag(input_id), command),
            refresh="play",
            delay=1.0,
        )

    async def async_media_play(self) -> None:
        await self._transport("Play")

    async def async_media_pause(self) -> None:
        await self._transport("Pause")

    async def async_media_stop(self) -> None:
        await self._transport("Stop")

    async def async_media_next_track(self) -> None:
        if self._kind == "tuner":
            await self._step_preset(1)
        else:
            await self._transport(PLAYBACK_NEXT)

    async def async_media_previous_track(self) -> None:
        if self._kind == "tuner":
            await self._step_preset(-1)
        else:
            await self._transport(PLAYBACK_PREVIOUS)

    async def async_set_shuffle(self, shuffle: bool) -> None:
        # The device only offers a toggle.
        if shuffle != self.shuffle:
            await self.coordinator.async_command(
                self.api.set_shuffle(),
                refresh="play",
                delay=1.0,
                **{"play.shuffle": shuffle},
            )

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        """The device only toggles through its repeat modes: toggle until it matches."""
        tag = source_tag(self._value("input") or "")
        wanted = {mode: key for key, mode in _REPEAT_MODES.items()}[repeat]

        async def _cycle() -> None:
            await self.api.async_set_repeat_mode(tag, wanted)

        if wanted != self._play.get("repeat"):
            await self.coordinator.async_command(
                _cycle(), refresh="play", delay=0.5, **{"play.repeat": wanted}
            )

    async def _step_preset(self, step: int) -> None:
        await self.coordinator.async_step_preset(step)

    # --------------------------------------------------------- play/browse

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        if media_type == "info":  # placeholder rows in the browser
            return
        if self._kind == "tuner" and media_type == "scan":
            await self.coordinator.async_tuner_scan(
                "Auto Up" if media_id == "up" else "Auto Down"
            )
            return
        if self._kind == "tuner" and media_type == "preset":
            try:
                preset = int(media_id)
            except ValueError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="invalid_preset",
                    translation_placeholders={"preset": media_id},
                ) from err
            await self.coordinator.async_command(
                self.api.set_tuner_preset(preset, self._play.get("band") or "FM"),
                refresh="play",
                delay=1.0,
                **{"play.preset": str(preset)},
            )
            return
        # Browsed items carry their full path; the browser switches source and
        # navigates there itself, so this also works from another source.
        await self.coordinator.async_command(
            self._browser.async_play(media_id), refresh="play", delay=1.0
        )

    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        if self._value("power") != "on":
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="power_on_to_browse",
            )
        if self._kind == "tuner":
            return self._browse_tuner()
        return await self._browser.async_browse(media_content_id)

    def _browse_tuner(self) -> BrowseMedia:
        """Scan up / down and the stored presets of the active band."""
        band = self._play.get("band") or "FM"

        def item(title: str, media_type: str, media_id: str, icon: str) -> BrowseMedia:
            return BrowseMedia(
                title=title,
                # "channel" is drawn as a TV by Home Assistant and there is no
                # radio class, so the entries use the music note.
                media_class=MediaClass.TRACK,
                media_content_type=media_type,
                media_content_id=media_id,
                can_play=True,
                can_expand=False,
                thumbnail=None,
            )

        children = [
            item("Scan up", "scan", "up", "mdi:fast-forward"),
            item("Scan down", "scan", "down", "mdi:rewind"),
        ]
        stored = (self._value("tuner_presets") or {}).get(band, {})
        children += [
            item(f"{n}: {label}", "preset", str(n), "mdi:star")
            for n, label in sorted(stored.items())
        ]
        return BrowseMedia(
            title=f"Tuner {band}",
            media_class=MediaClass.DIRECTORY,
            media_content_type="tuner",
            media_content_id="tuner",
            can_play=False,
            can_expand=True,
            children=children,
        )