"""Media player platform tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.media_player import (
    ATTR_INPUT_SOURCE,
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    ATTR_MEDIA_REPEAT,
    ATTR_MEDIA_SHUFFLE,
    ATTR_MEDIA_VOLUME_LEVEL,
    ATTR_MEDIA_VOLUME_MUTED,
    DOMAIN as MP,
    RepeatMode,
    SERVICE_PLAY_MEDIA,
    SERVICE_SELECT_SOURCE,
)
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_MEDIA_NEXT_TRACK,
    SERVICE_MEDIA_PAUSE,
    SERVICE_MEDIA_PLAY,
    SERVICE_MEDIA_PREVIOUS_TRACK,
    SERVICE_MEDIA_STOP,
    SERVICE_REPEAT_SET,
    SERVICE_SHUFFLE_SET,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    SERVICE_VOLUME_DOWN,
    SERVICE_VOLUME_MUTE,
    SERVICE_VOLUME_SET,
    SERVICE_VOLUME_UP,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import fake_device as fd
from .conftest import put_keys, refresh

MP_ID = "media_player.living_room"


async def call(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        MP, service, {ATTR_ENTITY_ID: MP_ID, **data}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_state_netradio(hass: HomeAssistant, integration, device) -> None:
    device.state["play"] = fd.NETRADIO_PLAY
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.state == "playing"
    assert state.attributes["media_title"] == "Queen - Radio Ga Ga"
    assert state.attributes["media_album_name"] == "Bayern 1"
    assert state.attributes["volume_level"] == 0.33  # whole percent
    assert state.attributes["is_volume_muted"] is False
    assert "Tuner FM" in state.attributes["source_list"]
    assert state.attributes["source"] == "Net Radio"
    assert state.attributes["entity_picture"]


async def test_state_player_source(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "SERVER"
    device.state["play"] = fd.PLAYER_PLAY
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.attributes["media_artist"] == "The Artist"
    assert state.attributes["media_album_name"] == "The Album"
    assert state.attributes["media_duration"] == 200
    assert state.attributes["media_position"] == 10
    assert state.attributes["shuffle"] is True
    assert state.attributes["repeat"] == "all"


async def test_state_cd_and_aux(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "CD"
    device.state["play"] = (
        "<Play_Info><Playback_Info>Pause</Playback_Info><Track_Number>3</Track_Number>"
        "<Total_Tracks>12</Total_Tracks></Play_Info>"
    )
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.state == "paused"
    assert state.attributes["media_title"] == "Track 3 / 12"
    assert state.attributes["media_track"] == 3

    device.state["play"] = "<Play_Info><Playback_Info>Stop</Playback_Info></Play_Info>"
    await refresh(hass, integration)
    assert hass.states.get(MP_ID).attributes["media_title"] == "CD"

    device.state["input"] = "AUX1"
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.state == "on"
    assert state.attributes["media_title"] == "Aux 1"


async def test_state_tuner(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "TUNER"
    device.state["play"] = fd.FM_PLAY
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.attributes["media_title"] == "Artist - Song"
    assert state.attributes["media_artist"] == "RADIO X"  # the station
    assert state.attributes["media_channel"] == "RADIO X"
    assert state.attributes["media_content_type"] == "music"
    assert state.attributes["media_album_name"] == "FM 98.50 MHz • #3"
    assert state.attributes["source"] == "Tuner FM"

    device.state["play"] = fd.DAB_PLAY
    device.state["band"] = "DAB"
    await refresh(hass, integration)
    assert hass.states.get(MP_ID).attributes["source"] == "Tuner DAB"


async def test_standby(hass: HomeAssistant, integration, device) -> None:
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.state == "off"
    assert "entity_picture" not in state.attributes
    with pytest.raises(BrowseError):
        await hass.data["media_player"].get_entity(MP_ID).async_browse_media()


async def test_power_volume_mute(hass: HomeAssistant, integration, device) -> None:
    await call(hass, SERVICE_TURN_OFF)
    assert ("System", "Power_Control", "Power") in put_keys(device)
    await call(hass, SERVICE_TURN_ON)
    assert device.state["power"] == "On"
    await call(hass, SERVICE_VOLUME_SET, **{ATTR_MEDIA_VOLUME_LEVEL: 0.5})
    assert device.state["volume"] == 30
    await call(hass, SERVICE_VOLUME_UP)
    await call(hass, SERVICE_VOLUME_DOWN)
    await call(hass, SERVICE_VOLUME_MUTE, **{ATTR_MEDIA_VOLUME_MUTED: True})
    assert device.state["mute"] == "On"
    assert hass.states.get(MP_ID).attributes["is_volume_muted"] is True


async def test_transport(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "SERVER"
    device.state["play"] = fd.PLAYER_PLAY
    await refresh(hass, integration)
    for service in (
        SERVICE_MEDIA_PLAY, SERVICE_MEDIA_PAUSE, SERVICE_MEDIA_STOP,
        SERVICE_MEDIA_NEXT_TRACK, SERVICE_MEDIA_PREVIOUS_TRACK,
    ):
        await call(hass, service)
    values = [v for k, v in device.puts if k == ("Player", "Play_Control", "Playback")]
    assert values == ["Play", "Pause", "Stop", "Next", "Prev"]


async def test_shuffle_repeat(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "SERVER"
    device.state["play"] = fd.PLAYER_PLAY  # shuffle on, repeat all
    await refresh(hass, integration)
    await call(hass, SERVICE_SHUFFLE_SET, **{ATTR_MEDIA_SHUFFLE: True})  # no-op
    assert ("Player", "Play_Control", "Play_Mode", "Shuffle") not in put_keys(device)
    await call(hass, SERVICE_SHUFFLE_SET, **{ATTR_MEDIA_SHUFFLE: False})
    assert ("Player", "Play_Control", "Play_Mode", "Shuffle") in put_keys(device)

    await call(hass, SERVICE_REPEAT_SET, **{ATTR_MEDIA_REPEAT: RepeatMode.ALL})  # no-op
    n = len(device.puts)
    await call(hass, SERVICE_REPEAT_SET, **{ATTR_MEDIA_REPEAT: RepeatMode.OFF})
    assert len(device.puts) > n


async def test_select_source(hass: HomeAssistant, integration, device) -> None:
    await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: "CD"})
    assert device.state["input"] == "CD"
    await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: "Tuner DAB"})
    assert device.state["input"] == "TUNER" and device.state["band"] == "DAB"
    with pytest.raises(HomeAssistantError):
        await call(hass, SERVICE_SELECT_SOURCE, **{ATTR_INPUT_SOURCE: "Nope"})


async def test_tuner_play_media(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "TUNER"
    device.state["play"] = fd.FM_PLAY
    await refresh(hass, integration)

    await call(hass, SERVICE_MEDIA_NEXT_TRACK)
    assert device.state["preset"] == 1  # stored presets are 1 and 3: next from 3 wraps to 1
    await call(hass, SERVICE_MEDIA_PREVIOUS_TRACK)
    assert device.state["preset"] == 3

    for media_type, media_id in (("scan", "up"), ("scan", "down"), ("preset", "1"), ("info", "x")):
        await call(
            hass, SERVICE_PLAY_MEDIA,
            **{ATTR_MEDIA_CONTENT_TYPE: media_type, ATTR_MEDIA_CONTENT_ID: media_id},
        )
    assert ("Tuner", "Play_Control", "Tuning", "FM", "Freq") in put_keys(device)
    with pytest.raises(HomeAssistantError):
        await call(
            hass, SERVICE_PLAY_MEDIA,
            **{ATTR_MEDIA_CONTENT_TYPE: "preset", ATTR_MEDIA_CONTENT_ID: "abc"},
        )


async def test_browse_tuner(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "TUNER"
    device.state["play"] = fd.FM_PLAY
    await refresh(hass, integration)
    entity = hass.data["media_player"].get_entity(MP_ID)
    root = await entity.async_browse_media()
    titles = [c.title for c in root.children]
    assert titles[:2] == ["Scan up", "Scan down"]
    assert "1: 95.40 MHz" in titles
    assert {c.media_class for c in root.children} == {"track"}  # not the TV icon of "channel"


async def test_play_media_other_source_uses_browser(
    hass: HomeAssistant, integration, device
) -> None:
    with patch(
        "custom_components.yamaha_np560.browse.NetworkPlayerBrowser.async_play",
        new_callable=AsyncMock,
    ) as play:
        await call(
            hass, SERVICE_PLAY_MEDIA,
            **{ATTR_MEDIA_CONTENT_TYPE: "music", ATTR_MEDIA_CONTENT_ID: "x"},
        )
    play.assert_awaited_once_with("x")


async def test_command_failure(hass: HomeAssistant, integration, device) -> None:
    device.fail = True
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, SERVICE_TURN_ON)
    assert err.value.translation_key == "command_failed"


async def test_transport_without_input(hass: HomeAssistant, integration, device) -> None:
    entity = hass.data["media_player"].get_entity(MP_ID)
    integration.runtime_data.data["input"] = None
    with pytest.raises(HomeAssistantError):
        await entity._transport("Play")


async def test_media_image(hass: HomeAssistant, integration, device) -> None:
    entity = hass.data["media_player"].get_entity(MP_ID)
    coordinator = integration.runtime_data
    coordinator.data["play"] = {"art_url": "https://a/x.jpg", "cover_url": "https://b/y.jpg"}
    assert entity.media_image_url == "https://a/x.jpg"
    assert entity._art_candidates() == ["https://a/x.jpg", "https://b/y.jpg"]

    with (
        patch.object(coordinator.artwork, "async_fetch_image", AsyncMock(return_value=(b"raw", "image/jpeg"))),
        patch("custom_components.yamaha_np560.media_player.make_square", return_value=(b"sq", "image/jpeg")),
    ):
        assert await entity.async_get_media_image() == (b"sq", "image/jpeg")
    with (
        patch.object(coordinator.artwork, "async_fetch_image", AsyncMock(return_value=(b"raw", "image/jpeg"))),
        patch("custom_components.yamaha_np560.media_player.make_square", return_value=None),
    ):
        assert await entity.async_get_media_image() == (b"raw", "image/jpeg")
    with patch.object(coordinator.artwork, "async_fetch_image", AsyncMock(return_value=None)):
        image, mime = await entity.async_get_media_image()
        assert image and mime == "image/png"

    coordinator.data["play"] = {}
    from custom_components.yamaha_np560.artwork import DEFAULT_KEY

    assert entity.media_image_url == DEFAULT_KEY


async def test_airplay_shows_artist_as_music(hass: HomeAssistant, integration, device) -> None:
    device.state["input"] = "AirPlay"
    device.state["play"] = (
        "<Play_Info><Playback_Info>Play</Playback_Info><Meta_Info><Artist>Accept</Artist>"
        "<Album>Balls to the Wall</Album><Song>Balls to the Wall</Song></Meta_Info></Play_Info>"
    )
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert state.attributes["media_artist"] == "Accept"
    assert state.attributes["media_content_type"] == "music"


@pytest.mark.parametrize("source", ["AirPlay", "SPOTIFY"])
async def test_airplay_has_no_shuffle_or_repeat(
    hass: HomeAssistant, integration, device, source
) -> None:
    device.state["input"] = source
    device.state["play"] = fd.PLAYER_PLAY  # reports shuffle on / repeat all
    await refresh(hass, integration)
    state = hass.states.get(MP_ID)
    assert "shuffle" not in state.attributes and "repeat" not in state.attributes
    assert state.attributes["supported_features"] & 8192 == 0  # SHUFFLE_SET
    assert state.attributes["supported_features"] & 262144 == 0  # REPEAT_SET
    assert hass.states.get("switch.living_room_shuffle").state == "unavailable"
    assert hass.states.get("select.living_room_repeat").state == "unavailable"


async def test_tuner_without_station_name_shows_frequency(
    hass: HomeAssistant, integration, device
) -> None:
    device.state["input"] = "TUNER"
    device.state["play"] = fd.FM_PLAY.replace("<Program_Service>RADIO X</Program_Service>", "")
    await refresh(hass, integration)
    assert hass.states.get(MP_ID).attributes["media_artist"] == "FM 98.50 MHz"


async def test_spotify_has_no_progress_bar_or_play_time(
    hass: HomeAssistant, integration, device
) -> None:
    """The player reports 0 as the play time of Spotify: no progress bar, no time."""
    device.state["input"] = "SPOTIFY"
    device.state["play"] = fd.PLAYER_PLAY.replace("<Play_Time>10", "<Play_Time>0")
    await refresh(hass, integration)
    attrs = hass.states.get(MP_ID).attributes
    assert "media_duration" not in attrs and "media_position" not in attrs
    assert attrs["media_artist"] == "The Artist"
    assert hass.states.get("sensor.living_room_play_time").state == "unknown"
    device.state["input"] = "USB"  # other sources keep both
    await refresh(hass, integration)
    attrs = hass.states.get(MP_ID).attributes
    assert attrs["media_duration"] == 200 and attrs["media_position"] == 0
    assert hass.states.get("sensor.living_room_play_time").state == "0:00"
