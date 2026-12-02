"""Coordinator and setup tests."""

from __future__ import annotations

import time
from datetime import time as dtime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.yamaha_np560 import const
from custom_components.yamaha_np560.coordinator import OPTIMISTIC_HOLD

from . import fake_device as fd
from .conftest import put_keys, refresh


async def test_setup_and_unload(hass: HomeAssistant, integration, device) -> None:
    assert integration.state is ConfigEntryState.LOADED
    assert integration.runtime_data.data["model_name"] == "CRX-N560D"
    await hass.config_entries.async_unload(integration.entry_id)
    assert integration.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_offline(hass: HomeAssistant, entry, device) -> None:
    device.fail = True
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_update_failure_and_recovery(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    device.fail = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert hass.states.get("media_player.living_room").state == "unavailable"
    device.fail = False
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True


async def test_device_info(hass: HomeAssistant, integration, device) -> None:
    from homeassistant.helpers import device_registry as dr

    registry = dr.async_get(hass)
    dev = dr.async_entries_for_config_entry(registry, integration.entry_id)[0]
    assert dev.name == "Living Room"
    assert dev.model == "CRX-N560D"
    assert dev.sw_version == "1.2.3"
    assert ("mac", "aa:bb:cc:dd:ee:ff") in dev.connections


async def test_polling_interval(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    assert coordinator.update_interval == const.SCAN_INTERVAL_PLAYING  # net radio is playing
    device.state["play"] = "<Play_Info><Playback_Info>Stop</Playback_Info></Play_Info>"
    await refresh(hass, integration)
    assert coordinator.update_interval == const.SCAN_INTERVAL_ON
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    assert coordinator.update_interval == const.SCAN_INTERVAL_OFF


async def test_browser_active_skips_poll(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    coordinator.browser_active = True
    n = len(device.requests)
    await coordinator.async_refresh()
    assert len(device.requests) == n
    coordinator.browser_active = False


async def test_first_refresh_error_raises(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    coordinator._static = {}
    device.fail = True
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_play_info_failure_is_tolerated(hass: HomeAssistant, integration, device) -> None:
    device.fail_paths.add(("Player", "Play_Info"))
    await refresh(hass, integration)
    assert integration.runtime_data.data["play"] == {}
    assert hass.states.get("media_player.living_room").state == "on"


async def test_tuner_read_failures(hass: HomeAssistant, integration, device) -> None:
    # band missing in Play_Info -> asks the tuner; that read fails too
    device.state.update(input="TUNER", play="<Play_Info><FM/></Play_Info>")
    device.fail_paths.add(("Tuner", "Play_Control", "Band"))
    await refresh(hass, integration)
    assert integration.runtime_data.data["play"].get("band") == "FM"  # from the <FM> node

    device.state["play"] = "<Play_Info><Tuning/></Play_Info>"
    await refresh(hass, integration)
    assert not integration.runtime_data.data["play"].get("band")
    device.fail_paths.clear()
    await refresh(hass, integration)
    assert integration.runtime_data.data["play"]["band"] == "FM"

    # FM frequency read and preset list reads fail
    device.state["play"] = fd.FM_PLAY
    device.fail_paths.add(("Tuner", "Play_Control", "Tuning", "FM"))
    device.fail_paths.add(("Tuner", "Play_Control", "Preset", "FM", "Preset_Sel_Item"))
    coordinator = integration.runtime_data
    coordinator._presets_read.clear()
    await refresh(hass, integration)
    assert coordinator.data["play"]["frequency"] == "FM 98.50 MHz"
    assert coordinator._presets["FM"] == {1: "95.40 MHz", 3: "98.50 MHz"}  # old list kept


async def test_fm_frequency_from_device(hass: HomeAssistant, integration, device) -> None:
    device.state.update(input="TUNER", play=fd.FM_PLAY, fm_freq=10170)
    await refresh(hass, integration)
    play = integration.runtime_data.data["play"]
    assert play["freq_value"] == 101.7 and play["frequency"] == "FM 101.70 MHz"


async def test_slow_values_kept_in_standby(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    device.state["power"] = "Standby"
    coordinator._last_slow = float("-inf")
    device.state["eq_low"] = 9
    await refresh(hass, integration)
    assert coordinator.data["eq_low"] == 1  # not re-read while in standby
    device.state["power"] = "On"
    coordinator._last_slow = float("-inf")
    await refresh(hass, integration)
    assert coordinator.data["eq_low"] == 9


async def test_slow_group_failure_keeps_old_value(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    device.fail_paths.add(("System", "Sound", "Balance"))
    coordinator._last_slow = float("-inf")
    await refresh(hass, integration)
    assert coordinator.data["balance"] == 2


async def test_optimistic_overlay_expires(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    coordinator._apply_local({"volume": 33})
    assert coordinator.data["volume"] == 33
    await refresh(hass, integration)
    assert coordinator.data["volume"] == 33  # device still says 20: held
    coordinator._pending["volume"] = (33, time.monotonic() - 1)
    await refresh(hass, integration)
    assert coordinator.data["volume"] == 20
    assert "volume" not in coordinator._pending
    # device confirms -> pending dropped at once
    device.state["volume"] = 40
    coordinator._apply_local({"volume": 40})
    await refresh(hass, integration)
    assert "volume" not in coordinator._pending
    assert OPTIMISTIC_HOLD > 0


async def test_command_readback_failure_is_swallowed(hass: HomeAssistant, integration, device, caplog) -> None:
    coordinator = integration.runtime_data
    device.fail_paths.add(("System", "Basic_Status"))

    async def ok() -> None:
        return None

    await coordinator.async_command(ok(), refresh="basic")
    assert "Read-back after command failed" in caplog.text


async def test_section_refresh_errors(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    device.fail_paths.add(("System", "Sound", "Balance"))
    with pytest.raises(HomeAssistantError) as err:
        await coordinator._async_refresh_section("sound")
    assert err.value.translation_key == "refresh_failed"
    for section in ("settings", "timer", "play", "basic"):
        await coordinator._async_refresh_section(section)

    # delayed refresh that fails only logs
    coordinator._schedule_section_refresh("sound", 0.1)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_alarm_validation_and_defaults(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    with pytest.raises(ServiceValidationError) as err:
        await coordinator.async_set_alarm(start="99:99")
    assert err.value.translation_key == "invalid_alarm_time"
    coordinator.data["timer_start"] = None
    coordinator.data["timer_repeat"] = None
    coordinator.data["timer_volume"] = None
    await coordinator.async_set_alarm()
    assert device.state["timer_start"] == "06:30"
    assert device.state["timer_volume"] == 0


async def test_alarm_time_entity_invalid(hass: HomeAssistant, integration, device) -> None:
    entity = hass.data["time"].get_entity("time.living_room_alarm_time")
    integration.runtime_data.data["timer_start"] = "bad"
    assert entity.native_value is None
    integration.runtime_data.data["timer_start"] = None
    assert entity.native_value is None
    integration.runtime_data.data["timer_start"] = "07:05"
    assert entity.native_value == dtime(7, 5)


async def test_current_input_label_variants(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    assert coordinator.current_input_label() == "Net Radio"
    coordinator.data["input"] = None
    assert coordinator.current_input_label() is None
    coordinator.data["input"] = "UNKNOWN"
    assert coordinator.current_input_label() is None
    coordinator.data["input"] = "TUNER"
    coordinator.data["play"] = {}
    assert coordinator.current_input_label() == "Tuner FM"  # band unknown: first entry
    coordinator.data["play"] = {"band": "AM"}
    assert coordinator.current_input_label() is None


async def test_preset_stepping(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    device.state.update(input="TUNER", play=fd.FM_PLAY)
    await refresh(hass, integration)
    coordinator.data["tuner_presets"] = {"FM": {2: "a", 5: "b", 9: "c"}}

    async def step(current: str | None, direction: int) -> int:
        coordinator.data["play"]["preset"] = current
        device.puts.clear()
        await coordinator.async_step_preset(direction)
        return int(device.puts[-1][1])

    assert await step("5", 1) == 9
    assert await step("9", 1) == 2  # wraps
    assert await step("2", -1) == 9
    assert await step("4", 1) == 5  # empty slot: nearest above
    assert await step("4", -1) == 2  # nearest below
    assert await step("20", 1) == 2  # beyond the last: wraps
    assert await step("1", -1) == 9
    assert await step("-", 1) == 2  # unknown preset: start
    assert await step(None, -1) == 9
    coordinator.data["tuner_presets"] = {}
    assert await step("1", 1) == 2  # no list: counts through all 40 slots


async def test_tuner_scan_requires_band(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    coordinator.data["play"] = {}
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_tuner_scan("Auto Up")
    assert err.value.translation_key == "tuner_band_unknown"


async def test_artwork_background_lookup(hass: HomeAssistant, integration, device) -> None:
    from custom_components.yamaha_np560.artwork import ArtworkResolver

    coordinator = integration.runtime_data
    lookups: list[Any] = []

    async def resolve(self: ArtworkResolver, query: Any) -> str:
        lookups.append(query)
        self._cache[query] = "https://img/c.jpg"
        self.info[query] = {"title": "Real Song", "artist": "Real Artist", "album": "Real Album"}
        return "https://img/c.jpg"

    device.state.update(input="CD", play=(
        "<Play_Info><Playback_Info>Play</Playback_Info><Track_Number>2</Track_Number>"
        "<Total_Tracks>9</Total_Tracks><Meta_Info><Album>Disc</Album></Meta_Info></Play_Info>"
    ))
    with patch.object(ArtworkResolver, "async_resolve", resolve):
        await refresh(hass, integration)
        await refresh(hass, integration)
    assert lookups == [("disc", "|Disc|2|9")]  # only asked once
    play = coordinator.data["play"]
    assert play["cover_url"] == "https://img/c.jpg"
    assert play["meta"]["song"] == "Real Song" and play["meta"]["artist"] == "Real Artist"
    state = hass.states.get("media_player.living_room")
    assert state.attributes["media_title"] == "Real Song"


async def test_duration_from_lookup_when_player_sends_none(
    hass: HomeAssistant, integration, device
) -> None:
    from custom_components.yamaha_np560.artwork import ArtworkResolver

    async def resolve(self: ArtworkResolver, query: Any) -> str:
        self._cache[query] = ""
        self.durations[query] = 215
        return ""

    play = (
        "<Play_Info><Playback_Info>Play</Playback_Info><Play_Time>109</Play_Time>"
        "<Meta_Info><Artist>Joshua Radin</Artist><Album>We Were Here</Album>"
        "<Song>Amy's Song</Song></Meta_Info></Play_Info>"
    )
    device.state.update(input="SERVER", play=play)
    with patch.object(ArtworkResolver, "async_resolve", resolve):
        await refresh(hass, integration)
        await refresh(hass, integration)
    assert integration.runtime_data.data["play"]["duration"] == 215
    attrs = hass.states.get("media_player.living_room").attributes
    assert attrs["media_duration"] == 215 and attrs["media_position"] == 109
    # the player's own length always wins
    device.state["play"] = play.replace("<Play_Time>", "<Total_Time>300</Total_Time><Play_Time>")
    with patch.object(ArtworkResolver, "async_resolve", resolve):
        await refresh(hass, integration)
    assert hass.states.get("media_player.living_room").attributes["media_duration"] == 300


async def test_artwork_lookup_for_stale_query(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    coordinator.data["play"] = {"art_query": ("cover", "other")}
    with patch.object(coordinator.artwork, "async_resolve", AsyncMock(return_value="u")):
        await coordinator._async_lookup_artwork(("cover", "x"))
    assert "cover_url" not in coordinator.data["play"]
    # known miss: cached as '' -> no cover
    coordinator.artwork._cache[("logo", "Miss")] = ""
    play = {"meta": {"station": "Miss"}}
    coordinator._apply_artwork(play, "tuner")
    assert play["cover_url"] is None
    # looked-up but nothing found
    coordinator.data["play"] = {"art_query": ("cover", "x"), "meta": {}}
    with patch.object(coordinator.artwork, "async_resolve", AsyncMock(return_value="")):
        await coordinator._async_lookup_artwork(("cover", "x"))
    assert "cover_url" not in coordinator.data["play"]


async def test_input_entries(hass: HomeAssistant, integration, device) -> None:
    entries = integration.runtime_data.input_entries()
    assert entries["Tuner FM"] == ("TUNER", "FM")
    assert entries["CD"] == ("CD", None)
    assert put_keys(device) == []


async def test_get_range_default(hass: HomeAssistant, integration, device) -> None:
    coordinator = integration.runtime_data
    assert coordinator.get_range("volume", (0, 1, 1)) == (0, 60, 1)
    assert coordinator.get_range("nothing", (1, 2, 3)) == (1, 2, 3)
    coordinator.data["ranges"] = {}
    assert coordinator.volume_max == 60


async def test_optimistic_value_survives_background_updates(
    hass: HomeAssistant, integration, device
) -> None:
    """A re-publish of the data (e.g. artwork arriving) must not confirm the hold."""
    coordinator = integration.runtime_data
    coordinator._apply_local({"volume": 33})
    coordinator.async_set_updated_data({**coordinator._raw, "extra": 1})
    assert "volume" in coordinator._pending
    await coordinator._async_refresh_section("sound")
    assert coordinator.data["volume"] == 33
    assert "volume" in coordinator._pending
