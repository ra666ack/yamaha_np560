"""Data update coordinator for the Yamaha NP560."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    dab_block,
    format_frequency,
    ALARM_TIME_RE,
    PLAY_INFO_KINDS,
    NetworkPlayerApiClient,
    NetworkPlayerApiError,
    source_kind,
    source_tag,
)
from .artwork import ArtworkResolver, art_query
from .const import (
    DOMAIN,
    MAX_PRESETS,
    SCAN_INTERVAL_OFF,
    SCAN_INTERVAL_ON,
    SCAN_INTERVAL_PLAYING,
    PRESET_EMPTY_RETRY,
    SLOW_POLL_INTERVAL,
    VOLUME_STEP_DELAY,
)

_LOGGER = logging.getLogger(__name__)

DEFAULT_VOLUME_MAX = 60
OPTIMISTIC_HOLD = 6.0  # seconds an optimistic value outranks a stale device read
TUNER_BANDS = ("FM", "DAB")


class NetworkPlayerDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the player and expose one flat data dict.

    Data comes from three layers that are merged on every update:
    * static   - identity / capabilities, read once
    * slow     - sound, settings and timer, re-read every SLOW_POLL_INTERVAL
    * basic    - power, mute, volume, input, sleep, read on every poll
    """

    config_entry: YamahaNP560ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: YamahaNP560ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL_ON,
        )
        self.host: str = entry.data[CONF_HOST]
        self.api_client = NetworkPlayerApiClient(
            self.host, async_get_clientsession(hass)
        )
        self.artwork = ArtworkResolver(async_get_clientsession(hass), self.host)
        # Optimistic values held until the device confirms them (or HOLD_SECONDS pass),
        # so a poll that still reads the old value cannot flip the entity back.
        self._pending: dict[str, tuple[Any, float]] = {}
        self.auto_clock = False  # set by the 'Auto Clock Update' switch
        self._last_power: str | None = None
        self._presets: dict[str, dict[int, str]] = {}
        self._presets_read: dict[str, float] = {}
        self._preset_band: str | None = None
        self._slots: dict[
            str, int
        ] = {}  # preset slots per band as the player reports them
        # Station names learned while a preset is tuned: {band: {number: {freq, name}}}.
        self._names: dict[str, dict[str, dict[str, str]]] = {}
        self._names_candidate: tuple[str, int, str, str] | None = None
        # Which preset the player reported last, and for how many reads after a change
        # a DAB preset may be (re)learned.
        self._preset_seen: tuple[str, int] | None = None
        self._learn_window = 0
        self._names_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.preset_names"
        )
        self._art_pending: set[tuple[str, str]] = set()
        # Smooth volume change: the level we last sent and the one we are heading to.
        self._volume_now: int | None = None
        self._volume_target: int | None = None
        self._volume_busy = False
        self._static: dict[str, Any] = {}
        self._slow: dict[str, Any] = {}
        # Last data as read from the device, without optimistic values. Every
        # update is built from this, so the overlay can tell "the device now
        # reports the value" from "the value only comes from our own overlay".
        self._raw: dict[str, Any] = {}
        self._last_slow = float("-inf")
        # Set by the browser while it walks the device's list menus.
        self.browser_active = False

    # ---------------------------------------------------------- preset names

    async def async_load_names(self) -> None:
        """Load the station names learned in earlier sessions."""
        stored = await self._names_store.async_load()
        if isinstance(stored, dict):
            self._names = stored

    async def async_remove_names(self) -> None:
        await self._names_store.async_remove()

    def _preset_labels(self) -> dict[str, dict[int, str]]:
        """Stored presets as shown to the user: 'Station (98.50 MHz)' once the name is known.

        A name only counts while the preset still holds the frequency it was learned
        for; without a name the device's own label (the frequency) is kept.
        """
        labels: dict[str, dict[int, str]] = {}
        for band, presets in self._presets.items():
            known = self._names.get(band, {})
            if band == "DAB" and not presets:
                # The player lists no DAB presets (30 empty slots): offer the ones
                # that were learned while they were tuned.
                labels[band] = {
                    int(number): self._labelled(band, "", entry)
                    for number, entry in known.items()
                    if number.isdigit() and entry.get("freq") == ""
                }
                continue
            labels[band] = {
                number: self._labelled(band, label, known.get(str(number)))
                for number, label in presets.items()
            }
        return labels

    def _preset_data(self) -> dict[str, Any]:
        return {
            "tuner_presets": self._preset_labels(),
            "tuner_preset_slots": self._slots,
            "tuner_preset_ids": self._preset_ids(),
        }

    def _preset_ids(self) -> dict[str, dict[int, str]]:
        """DAB service ID of every learned preset (a channel holds many stations)."""
        return {
            band: {
                int(number): entry["id"]
                for number, entry in known.items()
                if number.isdigit() and entry.get("id")
            }
            for band, known in self._names.items()
        }

    @staticmethod
    def _labelled(band: str, label: str, entry: dict[str, str] | None) -> str:
        """Label of one preset: the learned name where it is still valid."""
        if not entry or entry.get("freq") != label:
            return label
        name = entry["name"]
        if band == "DAB":  # the device label is an opaque ID (e.g. 'ID110')
            tune = entry.get("tune", "")
            if tune.endswith(" MHz") and tune[:-4].replace(".", "", 1).isdigit():
                tune = dab_block(float(tune[:-4]))  # stored by an earlier test version
            detail = " • ".join(part for part in (tune, entry.get("id", "")) if part)
            return f"{name} ({detail})" if detail else name
        return label if name.lower() in label.lower() else f"{name} ({label})"

    def _learn_preset_name(self, play: dict[str, Any]) -> None:
        """Remember the station name (FM: RDS, DAB: service label) of the tuned preset.

        An FM name is only stored after it was seen twice in a row, because RDS names
        arrive piece by piece. Where the player lists no DAB presets, the tuned DAB
        preset is added to the list at once.
        """
        band = str(play.get("band"))
        try:
            number = int(str(play.get("preset")))
        except ValueError:
            return
        if self._preset_seen is None:
            self._learn_window = 0
        elif self._preset_seen != (band, number):
            self._learn_window = 3  # the preset was just selected: its station is new
        self._preset_seen = (band, number)
        window = self._learn_window
        self._learn_window = max(0, window - 1)
        label = self._presets.get(band, {}).get(number)
        unlisted = band == "DAB" and not self._presets.get(band)
        if unlisted:
            label = ""  # no device list to compare with
        name = " ".join(str(play.get("meta", {}).get("station") or "").split())[:32]
        freq = play.get("freq_value")
        if (
            band not in ("FM", "DAB")
            or label is None
            or not name
            or play.get("tuned") is False
        ):
            self._names_candidate = None
            return
        match = re.search(r"\d+(?:\.\d+)?", label)
        # A frequency in the label has to be the one that is tuned (a station tuned by
        # hand is no preset); FM labels always carry one, DAB labels may not.
        if (match is None and band == "FM") or (
            match is not None
            and "." in match.group()
            and (freq is None or abs(float(match.group()) - float(freq)) > 0.011)
        ):
            self._names_candidate = None
            return
        dab_id = str(play.get("dab", {}).get("id") or "") if band == "DAB" else ""
        known = self._names.get(band, {}).get(str(number))
        if band == "DAB" and known and known.get("freq") == label and not window:
            # A channel holds many stations, and the player keeps reporting the preset
            # after the tuner moved on: keep what the preset was learned for.
            if known.get("name") != name or (known.get("id") and known["id"] != dab_id):
                return
        candidate = (band, number, name, dab_id)
        if candidate != self._names_candidate and not (unlisted and not known):
            self._names_candidate = candidate
            return
        entry = {"freq": label, "name": name}
        if band == "DAB":
            if freq is not None:
                entry["tune"] = dab_block(float(freq))
            if dab_id:
                entry["id"] = dab_id
        if self._names.setdefault(band, {}).get(str(number)) != entry:
            self._names[band][str(number)] = entry
            self._names_store.async_delay_save(lambda: self._names, 5)

    # -------------------------------------------------------------- polling

    async def _async_update_data(self) -> dict[str, Any]:
        if self.browser_active and self.data:
            return self.data  # don't interleave polls with list navigation
        try:
            if not self._static:
                self._static = await self.api_client.async_get_static_info()
            basic = await self.api_client.async_get_basic_status()
        except NetworkPlayerApiError as err:
            raise UpdateFailed(f"Error communicating with Yamaha NP560: {err}") from err

        if time.monotonic() - self._last_slow >= SLOW_POLL_INTERVAL:
            await self._async_fetch_slow(basic.get("power") == "on")

        self._check_power_on(basic)
        play = await self._async_fetch_play(basic)
        self._set_interval(basic, play)
        self._raw = {
            **self._static,
            **self._slow,
            **basic,
            "play": play,
            **self._preset_data(),
        }
        return self._overlay(self._raw)

    async def _async_fetch_play(self, basic: dict[str, Any]) -> dict[str, Any]:
        """Now-playing info; empty when off or the source has none. Never raises."""
        input_id = basic.get("input")
        if basic.get("power") != "on" or source_kind(input_id) not in PLAY_INFO_KINDS:
            return {}
        try:
            play = await self.api_client.async_get_play_info(source_tag(str(input_id)))
        except NetworkPlayerApiError as err:
            _LOGGER.debug("Play info update failed: %s", err)
            return {}
        play["updated_at"] = dt_util.utcnow()
        if source_kind(input_id) in ("airplay", "spotify"):  # not implemented there
            play.pop("shuffle", None)
            play.pop("repeat", None)
        if source_kind(input_id) == "tuner" and not play.get("band"):
            # Play_Info did not say which band is active: ask the tuner directly.
            try:
                play["band"] = await self.api_client.async_get_tuner_band()
            except NetworkPlayerApiError as err:
                _LOGGER.debug("Tuner band read failed: %s", err)
        if band := play.get("band"):
            await self._async_update_presets(band)
        if play.get("band") == "FM":
            # Authoritative FM frequency (feeds the tuning slider).
            try:
                mhz = await self.api_client.async_get_tuner_fm_frequency()
            except NetworkPlayerApiError as err:
                _LOGGER.debug("FM frequency read failed: %s", err)
            else:
                if mhz is not None:
                    play.update(
                        freq_value=mhz,
                        freq_unit="MHz",
                        frequency=format_frequency("FM", mhz),
                    )
        if play.get("band"):
            self._learn_preset_name(play)  # after the authoritative frequency is in
        self._apply_artwork(play, source_kind(input_id))
        return play

    def _apply_artwork(self, play: dict[str, Any], kind: str) -> None:
        """Attach the cached Internet artwork URL; look it up in the background if new."""
        play["cover_url"] = None
        query = art_query(kind, play)
        play["art_query"] = query
        if query is None:
            return
        cached = self.artwork.cached(query)
        if cached is not None:
            play["cover_url"] = cached or None
            self._apply_disc_info(play, query)
            self._apply_duration(play, query)
        elif query not in self._art_pending:
            self._art_pending.add(query)
            self.config_entry.async_create_background_task(
                self.hass, self._async_lookup_artwork(query), f"{DOMAIN}_artwork"
            )

    async def _async_lookup_artwork(self, query: tuple[str, str]) -> None:
        try:
            url = await self.artwork.async_resolve(query)
        finally:
            self._art_pending.discard(query)
        play = self._raw.get("play") or {}
        if play.get("art_query") != query:
            return
        updated = {**play, "meta": {**play.get("meta", {})}}
        if url:
            updated["cover_url"] = url
        self._apply_disc_info(updated, query)
        self._apply_duration(updated, query)
        self.async_set_updated_data({**self._raw, "play": updated})

    def _apply_duration(self, play: dict[str, Any], query: tuple[str, str]) -> None:
        """Use the track length from the online lookup where the player sends none."""
        seconds = self.artwork.durations.get(query)
        if seconds and not play.get("duration"):
            play["duration"] = seconds
            play["duration_estimated"] = True

    def _apply_disc_info(self, play: dict[str, Any], query: tuple[str, str]) -> None:
        """Fill in artist / title of a CD track from the online lookup (never overrides)."""
        for key, value in (self.artwork.info.get(query) or {}).items():
            target = {"title": "song"}.get(key, key)
            play["meta"].setdefault(target, value)

    async def _async_update_presets(self, band: str) -> None:
        """Read the stored presets of ``band`` (cached, re-read every SLOW_POLL_INTERVAL)."""
        last = self._presets_read.get(band, float("-inf"))
        # An empty list is read again soon: the player may answer with no presets
        # right after the band was switched (e.g. to DAB) and fill them in later.
        interval = SLOW_POLL_INTERVAL if self._presets.get(band) else PRESET_EMPTY_RETRY
        if band != self._preset_band:
            self._preset_band = band
            last = float("-inf")  # band just changed: read its presets now
        if time.monotonic() - last < interval:
            return
        try:
            (
                self._presets[band],
                self._slots[band],
            ) = await self.api_client.async_get_tuner_preset_table(band)
        except NetworkPlayerApiError as err:
            _LOGGER.debug("Preset list read failed (%s): %s", band, err)
            return
        self._presets_read[band] = time.monotonic()

    async def _async_fetch_slow(self, power_on: bool = True) -> None:
        """Refresh rarely-changing values. A failing group keeps its last values."""
        if self._slow and not power_on:
            # Standby: keep the last known values (alarm, sound, settings) untouched
            # and re-read them as soon as the player is switched on.
            return
        for fetch in (
            self.api_client.async_get_sound,
            self.api_client.async_get_settings,
            self.api_client.async_get_timer,
        ):
            try:
                self._slow.update(await fetch())
            except NetworkPlayerApiError as err:
                _LOGGER.debug("Slow update failed (%s): %s", fetch.__name__, err)
        self._last_slow = time.monotonic()

    @callback
    def _check_power_on(self, basic: dict[str, Any]) -> None:
        """Sync the device clock when the player has just been switched on."""
        power = basic.get("power")
        previous, self._last_power = self._last_power, power
        if self.auto_clock and power == "on" and previous not in (None, "on"):
            self.config_entry.async_create_background_task(
                self.hass, self._async_sync_clock(), f"{DOMAIN}_auto_clock"
            )

    async def _async_sync_clock(self) -> None:
        await asyncio.sleep(5)  # the player needs a moment after power-on
        try:
            await self.api_client.set_clock(dt_util.now())
        except NetworkPlayerApiError as err:
            _LOGGER.warning("Automatic clock update failed: %s", err)
        else:
            _LOGGER.debug("Device clock updated after power on")

    def _set_interval(
        self, basic: dict[str, Any], play: dict[str, Any] | None = None
    ) -> None:
        """Poll fastest while playing, normally while on, slowly in standby."""
        if basic.get("power") != "on":
            self.update_interval = SCAN_INTERVAL_OFF
        elif (play or {}).get("playback") == "play":
            self.update_interval = SCAN_INTERVAL_PLAYING
        else:
            self.update_interval = SCAN_INTERVAL_ON

    # ------------------------------------------------------------- commands

    async def async_command(
        self,
        command: Awaitable[None],
        *,
        refresh: str | None = None,
        delay: float = 0.0,
        **optimistic: Any,
    ) -> None:
        """Run an API command.

        ``optimistic`` values are applied to the data immediately. ``refresh``
        ("basic", "play", "sound", "settings" or "timer") reads the device back, right
        away or after ``delay`` seconds in the background.
        """
        try:
            await command
        except NetworkPlayerApiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        if optimistic:
            self._apply_local(optimistic)
        if not refresh:
            return
        if delay:
            self._schedule_section_refresh(refresh, delay)
            return
        try:
            await self._async_refresh_section(refresh)
        except HomeAssistantError as err:
            _LOGGER.debug("Read-back after command failed: %s", err)

    # --------------------------------------------------------------- volume

    @property
    def volume_step(self) -> int:
        return max(1, self.get_range("volume", (0, DEFAULT_VOLUME_MAX, 1))[2])

    def volume_goal(self) -> int | None:
        """Where the volume is heading (or stands): the base for relative changes."""
        if self._volume_busy and self._volume_target is not None:
            return self._volume_target
        volume: int | None = (self.data or {}).get("volume")
        return volume

    async def async_change_volume(self, direction: int) -> None:
        """One volume step up (+1) or down (-1), added to a change that is under way."""
        goal = self.volume_goal()
        if goal is None:
            await self.async_command(
                self.api_client.step_volume("Up" if direction > 0 else "Down"),
                refresh="basic",
            )
            return
        await self.async_set_volume(goal + direction * self.volume_step)

    async def async_set_volume(self, target: int) -> None:
        """Move the volume to ``target`` in small steps, without blocking the caller.

        The first step is sent right away (so a failure reaches the caller); the rest
        runs in the background, VOLUME_STEP_DELAY apart. A new call while a change is
        under way only moves the target, and the running change follows it.
        """
        low, high, _ = self.get_range("volume", (0, DEFAULT_VOLUME_MAX, 1))
        self._volume_target = max(low, min(high, int(target)))
        if self._volume_busy:
            return
        current = (self.data or {}).get("volume")
        self._volume_now = current if isinstance(current, int) else None
        self._volume_busy = True
        try:
            done = await self._async_volume_step()
        except BaseException:
            self._volume_busy = False
            raise
        if done:
            self._volume_busy = False
            await self._async_volume_readback()
            return
        self.config_entry.async_create_background_task(
            self.hass, self._async_volume_ramp(), f"{DOMAIN}_volume_ramp"
        )

    async def _async_volume_step(self) -> bool:
        """Send the next step; True when the target is reached."""
        target = self._volume_target
        now = self._volume_now
        if target is None or target == now:
            return True
        if now is None:  # level unknown: no steps possible
            nxt = target
        else:
            unit = self.volume_step
            move = min(abs(target - now), unit)  # always one increment at a time
            nxt = now + move if target > now else now - move
        await self.async_command(self.api_client.set_volume(nxt), volume=nxt)
        self._volume_now = nxt
        return nxt == self._volume_target

    async def _async_volume_ramp(self) -> None:
        try:
            while True:
                await asyncio.sleep(VOLUME_STEP_DELAY)
                if await self._async_volume_step():
                    break
        except HomeAssistantError as err:
            _LOGGER.warning("Volume change stopped: %s", err)
        finally:
            self._volume_busy = False
        await self._async_volume_readback()

    async def _async_volume_readback(self) -> None:
        try:
            await self._async_refresh_section("basic")
        except HomeAssistantError as err:
            _LOGGER.debug("Read-back after volume change failed: %s", err)

    async def async_set_alarm(
        self,
        *,
        start: str | None = None,
        volume: int | None = None,
        repeat: str | None = None,
    ) -> None:
        """Change one or more alarm parameters, keeping the others."""
        data = self.data
        start = start or data.get("timer_start") or "06:30"
        repeat = repeat or data.get("timer_repeat") or "once"
        if not ALARM_TIME_RE.fullmatch(start):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_alarm_time",
                translation_placeholders={"time": start},
            )
        if volume is None:
            volume = data.get("timer_volume") or 0
        await self.async_command(
            self.api_client.set_alarm_param(start, volume, repeat),
            refresh="timer",
            delay=1.0,
            timer_start=start,
            timer_volume=volume,
            timer_repeat=repeat,
        )

    @callback
    def _apply_local(
        self, values: dict[str, Any], hold: float = OPTIMISTIC_HOLD
    ) -> None:
        """Apply optimistic values now. Keys like 'play.band' address the play dict."""
        expires = time.monotonic() + hold
        for key, value in values.items():
            if key in self._slow:
                self._slow[key] = value
            self._pending[key] = (value, expires)
        self.async_set_updated_data(self._raw or self.data)

    def _overlay(self, data: dict[str, Any]) -> dict[str, Any]:
        """Show pending optimistic values until the device confirms them or they expire."""
        if not self._pending:
            return data
        now = time.monotonic()
        data = {**data}
        play = {**(data.get("play") or {})}
        for key, (value, expires) in list(self._pending.items()):
            target = play if key.startswith("play.") else data
            name = key.removeprefix("play.")
            if now >= expires or target.get(name) == value:
                del self._pending[key]
                continue
            target[name] = value
        if play or "play" in data:
            data["play"] = play
        return data

    @callback
    def async_set_updated_data(self, data: dict[str, Any]) -> None:
        """Publish ``data`` (device values only) with the optimistic values on top."""
        self._raw = data
        super().async_set_updated_data(self._overlay(data))

    async def _async_refresh_section(self, section: str) -> None:
        try:
            if section == "basic":
                basic = await self.api_client.async_get_basic_status()
                self._check_power_on(basic)
                play = await self._async_fetch_play(basic)
                self._set_interval(basic, play)
                self.async_set_updated_data(
                    {**self._raw, **basic, "play": play, **self._preset_data()}
                )
                return
            if section == "play":
                play = await self._async_fetch_play(self._raw)
                self.async_set_updated_data(
                    {**self._raw, "play": play, **self._preset_data()}
                )
                return
            fetch = {
                "sound": self.api_client.async_get_sound,
                "settings": self.api_client.async_get_settings,
                "timer": self.api_client.async_get_timer,
            }[section]
            self._slow.update(await fetch())
            self.async_set_updated_data({**self._raw, **self._slow})
        except NetworkPlayerApiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    def _schedule_section_refresh(self, section: str, delay: float) -> None:
        async def _delayed() -> None:
            await asyncio.sleep(delay)
            try:
                await self._async_refresh_section(section)
            except HomeAssistantError as err:
                _LOGGER.debug("Delayed refresh failed: %s", err)

        self.config_entry.async_create_background_task(
            self.hass, _delayed(), f"{DOMAIN}_refresh_{section}"
        )

    # --------------------------------------------------------------- inputs

    def input_entries(self) -> dict[str, tuple[str, str | None]]:
        """Selectable inputs: label -> (input id, tuner band). The tuner is split FM / DAB."""
        entries: dict[str, tuple[str, str | None]] = {}
        for input_id, name in (self.data or {}).get("input_names", {}).items():
            if source_kind(input_id) == "tuner":
                for band in TUNER_BANDS:
                    entries[f"{name} {band}"] = (input_id, band)
            else:
                entries[name] = (input_id, None)
        return entries

    def current_input_label(self) -> str | None:
        data = self.data or {}
        input_id = data.get("input")
        if input_id is None:
            return None
        band = (data.get("play") or {}).get("band")
        fallback = None
        for label, (entry_id, entry_band) in self.input_entries().items():
            if entry_id != input_id:
                continue
            if entry_band is None or entry_band == band:
                return label
            fallback = fallback or label
        return fallback if source_kind(input_id) == "tuner" and not band else None

    async def async_select_input(self, label: str) -> None:
        """Switch input; for 'Tuner FM' / 'Tuner DAB' also set the band."""
        if (entry := self.input_entries().get(label)) is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="unknown_input",
                translation_placeholders={"input": label},
            )
        input_id, band = entry

        async def _switch() -> None:
            await self.api_client.set_source(input_id)
            if band:
                await asyncio.sleep(1.5)  # let the tuner become the active input
                await self.api_client.set_tuner_band(band)

        optimistic: dict[str, Any] = {"input": input_id}
        if band:
            optimistic["play.band"] = band
        await self.async_command(
            _switch(), refresh="basic", delay=2.5 if band else 1.0, **optimistic
        )

    # -------------------------------------------------------------- tuner

    async def async_step_preset(self, step: int) -> None:
        """Preset up (+1) / down (-1) through the stored presets of the active band."""
        play = (self.data or {}).get("play") or {}
        band = play.get("band") or "FM"
        stored = sorted(
            ((self.data or {}).get("tuner_presets") or {}).get(band, {})
        ) or list(range(1, MAX_PRESETS + 1))
        try:
            current = int(str(play.get("preset")))
        except ValueError:
            current = stored[0] - 1 if step > 0 else stored[-1] + 1
        if current in stored:
            preset = stored[(stored.index(current) + step) % len(stored)]
        else:  # current slot is empty: nearest stored one in that direction
            ahead = [p for p in stored if p > current] or stored
            behind = [p for p in stored if p < current] or stored
            preset = ahead[0] if step > 0 else behind[-1]
        await self.async_command(
            self.api_client.set_tuner_preset(preset, band),
            refresh="play",
            delay=1.0,
            **{"play.preset": str(preset)},
        )

    async def async_tuner_scan(self, direction: str) -> None:
        """Auto scan to the next / previous station (FM) or service (DAB)."""
        band = ((self.data or {}).get("play") or {}).get("band")
        if band not in TUNER_BANDS:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="tuner_band_unknown",
            )
        await self.async_command(
            self.api_client.set_tuner_search(band, direction), refresh="play", delay=2.0
        )

    # -------------------------------------------------------------- helpers

    def get_range(
        self, name: str, default: tuple[int, int, int]
    ) -> tuple[int, int, int]:
        """Return (min, max, step) reported by the device, or ``default``."""
        rng = (self.data or {}).get("ranges", {}).get(name)
        if not rng:
            return default
        return rng["min"], rng["max"], rng["step"]

    @property
    def volume_max(self) -> int:
        return self.get_range("volume", (0, DEFAULT_VOLUME_MAX, 1))[1]


type YamahaNP560ConfigEntry = ConfigEntry[NetworkPlayerDataUpdateCoordinator]
