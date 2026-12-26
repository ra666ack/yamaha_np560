"""API client tests against the fake device."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.yamaha_np560 import api as api_mod
from custom_components.yamaha_np560.api import (
    NetworkPlayerApiClient,
    NetworkPlayerApiError,
    _normalize_time,
    clean_text,
    format_frequency,
    parse_presets,
    source_kind,
    source_tag,
)

from . import fake_device as fd
from .conftest import HOST


@pytest.fixture
def client(hass: HomeAssistant, device: fd.FakeDevice) -> NetworkPlayerApiClient:
    return NetworkPlayerApiClient(HOST, async_get_clientsession(hass))


async def test_static_info(client, device) -> None:
    info = await client.async_get_static_info()
    assert info["model_name"] == "CRX-N560D"
    assert info["network_name"] == "Living Room"
    assert info["input_names"]["NET RADIO"] == "Net Radio"
    assert info["ranges"]["volume"] == {"min": 0, "max": 60, "step": 1}
    assert "bad" not in info["ranges"]
    assert info["ranges"]["dimmer"]["max"] == 3
    assert info["mac_address"] == "AA:BB:CC:DD:EE:FF"
    assert info["dhcp"] == "Off"
    assert info["destination"] == "BG"
    assert info["mac_filter_mode"] == "Off"
    assert info["mac_filter_addresses"] == "AA:BB:CC:DD:EE:FF"
    assert info["tuner_config"]["rds"] is True
    assert info["tuner_config"]["fm_range"] == {"min": 87.5, "max": 108.0, "step": 0.05, "unit": "MHz"}
    assert info["firmware_update_available"] is False


async def test_static_info_without_optional_parts(client, device) -> None:
    device.no_desc = True
    device.no_tuner_config = True
    device.fail_paths.add(("System", "Misc", "Update", "Yamaha_Network_Site", "Status"))
    device.fail_paths.add(("System", "Misc", "Network", "MAC_Address_Filter"))
    device.fail_paths.add(("System", "Service", "Info"))
    info = await client.async_get_static_info()
    # Still resilient: the UPnP description failed, but the XML Network_Name didn't.
    assert info["network_name"] == "Living Room"
    assert "tuner_config" not in info
    assert "firmware_update" not in info
    assert "mac_filter_mode" not in info
    assert "destination" not in info


async def test_network_name_empty_keeps_upnp_value(client, device) -> None:
    device.state["network_name"] = ""
    info = await client.async_get_static_info()
    assert info["network_name"] == "Living Room"  # from the UPnP description, not overwritten


async def test_network_name_xml_overrides_upnp(client, device) -> None:
    # If the player was renamed (via our Text entity or the device's own Web
    # Control page) after the UPnP description was last cached, the live XML
    # value wins: it is the one that "Rename" actually changes.
    device.state["network_name"] = "Yamaha SZ"
    info = await client.async_get_static_info()
    assert info["network_name"] == "Yamaha SZ"


async def test_mac_filter_no_configured_addresses(client, device, monkeypatch) -> None:
    async def all_zero(cmd, body):
        return ET.fromstring(
            '<YAMAHA_AV RC="0"><System><Misc><Network><MAC_Address_Filter>'
            "<Mode>On</Mode><Address><Number_1>000000000000</Number_1>"
            "<Number_2>000000000000</Number_2></Address>"
            "</MAC_Address_Filter></Network></Misc></System></YAMAHA_AV>"
        )

    monkeypatch.setattr(client, "_request", all_zero)
    assert await client._async_get_mac_filter() == {
        "mac_filter_mode": "On",
        "mac_filter_addresses": "",
    }


async def test_firmware_update_states(client, device) -> None:
    device.state["update"] = "Available"
    assert (await client.async_get_firmware_update())["firmware_update_available"] is True
    device.state["update"] = "Not available"
    assert (await client.async_get_firmware_update())["firmware_update_available"] is False
    device.state["update"] = ""
    with pytest.raises(NetworkPlayerApiError):
        await client.async_get_firmware_update()


async def test_desc_without_device(client, aioclient_mock, device) -> None:
    from .conftest import DESC_URL

    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text="<root xmlns='urn:schemas-upnp-org:device-1-0'/>")
    assert await client._async_get_presentation_info() == {}
    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text="<not-xml")
    assert await client._async_get_presentation_info() == {}


async def test_missing_config_sections(client, device) -> None:
    device.fail_paths.add(("System", "Config"))
    with pytest.raises(NetworkPlayerApiError):
        await client.async_get_static_info()


async def test_config_without_config_node(client, device, monkeypatch) -> None:
    async def empty(cmd, body):
        return ET.fromstring('<YAMAHA_AV RC="0"/>')

    monkeypatch.setattr(client, "_request", empty)
    with pytest.raises(NetworkPlayerApiError):
        await client._async_get_system_config()
    with pytest.raises(NetworkPlayerApiError):
        await client._async_get_tuner_config()
    assert await client._async_get_network_info() == {}
    assert (await client.async_get_list_info())["items"] == []
    assert (await client.async_get_play_info("TUNER"))["band"] is None
    assert (await client.async_get_play_info("CD"))["band"] is None
    assert (await client.async_get_timer())["timer_start"] is None


async def test_request_errors(client, device) -> None:
    device.fail = True
    with pytest.raises(NetworkPlayerApiError):
        await client.async_get_basic_status()
    device.fail = False
    device.garbage = True
    with pytest.raises(NetworkPlayerApiError):
        await client.async_get_basic_status()
    device.garbage = False
    device.fail_paths.add(("System", "Basic_Status"))
    with pytest.raises(NetworkPlayerApiError, match="error code 3"):
        await client.async_get_basic_status()


async def test_get_text_missing(client, device) -> None:
    with pytest.raises(NetworkPlayerApiError):
        await client._get_text("System", "Nope")
    device.state["enhancer"] = ""
    assert await client._get_text("System", "Sound", "Enhancer") is None


async def test_basic_sound_settings_timer(client, device) -> None:
    basic = await client.async_get_basic_status()
    assert basic == {
        "power": "on", "sleep": "off", "mute": "off", "input": "NET RADIO", "volume": 20
    }
    sound = await client.async_get_sound()
    assert sound == {
        "eq_low": 1, "eq_mid": 0, "eq_high": -1, "balance": 2, "enhancer": "on", "dimmer": 2
    }
    settings = await client.async_get_settings()
    assert settings == {
        "auto_power_off": "8 h", "standby_mode": "normal", "firmware_update": "unavailable"
    }
    timer = await client.async_get_timer()
    assert timer == {
        "timer_mode": "off", "timer_start": "06:30", "timer_repeat": "once", "timer_volume": 15
    }


async def test_setters(client, device) -> None:
    await client.set_power(True)
    await client.set_power(False)
    await client.set_mute(True)
    await client.set_volume(12)
    await client.step_volume("Up")
    await client.set_source("CD")
    await client.set_clock(datetime(2026, 1, 2, 3, 4, 5))
    await client.toggle_cd_tray()
    await client.set_sleep_timer("30 min")
    await client.set_enhancer(True)
    await client.set_standby_mode("auto")
    await client.set_equalizer("low", 3)
    await client.set_balance(-1)
    await client.set_dimmer(1)
    await client.set_alarm_mode(True)
    await client.set_alarm_param("07:15", 20, "daily")
    await client.list_control("Jump_Line", "Line_1")
    await client.start_playback()
    await client.player_control("fast_forward_start")
    await client.set_playback("CD", "next")
    await client.set_shuffle()
    await client.set_repeat()
    await client.set_network_name("Living Room")
    sent = dict(device.puts)
    assert sent[("System", "Misc", "Network", "Network_Name")] == "Living Room"
    assert device.state["network_name"] == "Living Room"
    assert sent[("System", "Misc", "Clock", "Param")] == "2026:01:02:03:04:05"
    assert sent[("System", "Power_Control", "Saving")] == "Auto"
    assert sent[("Player", "Play_Control", "Playback")] == "Next"
    assert device.state["timer_start"] == "07:15"
    assert device.state["timer_repeat"] == "Daily"
    with pytest.raises(ValueError):
        await client.set_equalizer("bass", 1)
    with pytest.raises(ValueError):
        await client.set_alarm_param("25:99", 1, "once")


async def test_tuner_commands(client, device) -> None:
    await client.set_tuner_preset(4, "dab")
    await client.set_tuner_preset(5, "")
    await client.set_tuner_fm_frequency("101.5")
    assert device.state["fm_freq"] == 10150
    assert await client.async_get_tuner_fm_frequency() == 101.5
    await client.set_tuner_band("dab")
    assert await client.async_get_tuner_band() == "DAB"
    device.state["band"] = "FM"
    assert await client.async_get_tuner_preset("FM") == 5
    device.state["preset"] = 0
    assert await client.async_get_tuner_preset("fm") is None
    assert await client.async_get_tuner_presets("FM") == {1: "95.40 MHz", 3: "98.50 MHz"}
    assert await client.async_get_tuner_presets("DAB") == {1: "BBC R2"}
    for band, direction in (
        ("FM", "up"), ("FM", "Auto Down"), ("DAB", "Up"), ("DAB", "Auto Down"),
        ("DAB", "Other"), ("AM", "Up"),
    ):
        await client.set_tuner_search(band, direction)
    keys = [k for k, _ in device.puts]
    assert ("Tuner", "Play_Control", "Service") in keys


async def test_presets_missing_and_freq_missing(client, device, monkeypatch) -> None:
    async def empty(cmd, body):
        return ET.fromstring('<YAMAHA_AV RC="0"/>')

    monkeypatch.setattr(client, "_request", empty)
    assert await client.async_get_tuner_presets("FM") == {}
    assert await client.async_get_tuner_fm_frequency() is None
    assert await client.async_get_tuner_band() is None


async def test_repeat_mode(client, device) -> None:
    device.state["play"] = fd.PLAYER_PLAY  # repeat = all
    await client.async_set_repeat_mode("CD", "all")
    await client.async_set_repeat_mode("CD", "off")  # never reached: runs all 3 attempts
    assert sum(1 for k, _ in device.puts if k[-2:] == ("Play_Mode", "Repeat")) == 4


async def test_list_info(client, device) -> None:
    info = await client.async_get_list_info()
    assert info["menu_name"] == "Stations"
    assert info["menu_layer"] == 2
    assert [i["title"] for i in info["items"]] == ["Folder", "Station A"]
    assert info["max_line"] == 3


async def test_play_info_tuner_bands(client, device) -> None:
    device.state["play"] = fd.FM_PLAY
    fm = await client.async_get_play_info("TUNER")
    assert fm["band"] == "FM"
    assert fm["frequency"] == "FM 98.50 MHz"
    assert fm["meta"] == {
        "genre": "Pop", "station": "RADIO X", "song": "Artist - Song", "description": "Hello"
    }
    assert fm["tuned"] is True and fm["playback"] == "play" and fm["preset"] == "3"

    device.state["play"] = fd.DAB_PLAY
    dab = await client.async_get_play_info("TUNER")
    assert dab["frequency"] == "DAB 174.928 MHz"
    assert dab["dab"]["bitrate"] == 128 and dab["dab"]["plus"] is True
    assert dab["tuned"] is True

    device.state["play"] = fd.AM_PLAY
    am = await client.async_get_play_info("TUNER")
    assert am["frequency"] == "AM 909 kHz"
    assert am["tuned"] is False and am["playback"] == "stop"


async def test_play_info_player(client, device) -> None:
    device.state["play"] = fd.PLAYER_PLAY
    info = await client.async_get_play_info("SPOTIFY")
    assert info["meta"] == {"artist": "The Artist", "album": "The Album", "song": "The Song"}
    assert info["position"] == 10 and info["duration"] == 200
    assert info["track"] == 2 and info["total_tracks"] == 9
    assert info["shuffle"] is True and info["repeat"] == "all"
    assert info["art_url"] == f"http://{HOST}/YamahaRemoteControl/art.jpg"

    device.state["play"] = fd.NETRADIO_PLAY
    radio = await client.async_get_play_info("NET_RADIO")
    assert radio["meta"]["station"] == "Bayern 1"
    assert radio["meta"]["song"] == "Queen - Radio Ga Ga"
    assert radio["meta"]["track_artist"] == "Queen"
    assert radio["meta"]["track_title"] == "Radio Ga Ga"
    assert radio["raw"]["playback_info"] == "Play"

    device.state["play"] = (
        "<Play_Info><Playback_Info>Pause</Playback_Info><Shuffle>Off</Shuffle>"
        "<Album_ART><URL>http://x/a.png</URL></Album_ART></Play_Info>"
    )
    paused = await client.async_get_play_info("CD")
    assert paused["playback"] == "pause" and paused["shuffle"] is False
    assert paused["art_url"] == "http://x/a.png"


def test_helpers() -> None:
    assert format_frequency("FM", 98.5) == "FM 98.50 MHz"
    assert format_frequency("DAB", 174.9281, with_band=False) == "174.928 MHz"
    assert format_frequency("AM", 909, "kHz") == "AM 909 kHz"
    assert format_frequency(None, 909, "kHz") == "909 kHz"
    assert clean_text(None) == ""
    assert clean_text("Ã¶l &amp; Gas ") == "öl & Gas"
    assert clean_text("日本") == "日本"
    assert _normalize_time("6:5") == "06:05"
    assert _normalize_time("24:00") is None
    assert _normalize_time("abc") is None
    assert _normalize_time(None) is None
    assert source_kind("NET RADIO") == "netradio"
    assert source_kind(None) == "other"
    assert source_tag("NET RADIO") == "NET_RADIO"
    assert api_mod._to_int("x") is None
    assert api_mod._to_int(None) is None
    assert api_mod._lower("  ") is None
    assert api_mod._asserted(None, "x") is None
    assert api_mod._playback_state(None) is None
    assert api_mod._playback_state("assert") == "play"


def test_parse_presets_variants() -> None:
    items = ET.fromstring(
        "<P><Item_7>FM 90.00 MHz</Item_7><Item_8>---</Item_8><Item_9>99 : x</Item_9>"
        "<Other>DAB One</Other><Item_5>5. AM 909</Item_5></P>"
    )
    assert parse_presets(items) == {7: "90.00 MHz", 4: "One", 5: "909"}


def test_ftfy_missing(monkeypatch) -> None:
    monkeypatch.setattr(api_mod, "_ftfy_fix", None)
    assert api_mod.clean_text(" a ") == "a"


async def test_play_info_airplay_alternative_tags(client, device) -> None:
    device.state["play"] = (
        "<Play_Info><Playback_Info>Play</Playback_Info><Track_Number>3</Track_Number>"
        "<Meta_Info><Artist_Name>Someone</Artist_Name><Title>Tune</Title>"
        "<Album_Title>Disc</Album_Title></Meta_Info></Play_Info>"
    )
    info = await client.async_get_play_info("AIRPLAY")
    assert info["meta"] == {"artist": "Someone", "song": "Tune", "album": "Disc"}
    assert info["track"] == 3


async def test_encrypted_ymf_picture_is_ignored(client, device) -> None:
    device.state["play"] = (
        "<Play_Info><Playback_Info>Play</Playback_Info><Meta_Info><Artist>A</Artist></Meta_Info>"
        "<Album_ART><URL>/YamahaRemoteControl/art/14</URL><ID>14</ID><Format>YMF</Format></Album_ART></Play_Info>"
    )
    assert not (await client.async_get_play_info("SERVER")).get("art_url")
    device.state["play"] = device.state["play"].replace("YMF", "JPEG")
    assert (await client.async_get_play_info("SERVER"))["art_url"].endswith("/art/14")


async def test_auto_power_off_set_and_probe(client, device) -> None:
    await client.async_get_settings()
    await client.set_auto_power_off("12 h")
    assert device.state["auto_off"] == "12 Hr"
    await client.set_auto_power_off("Off")
    assert device.state["auto_off"] == "Off"
    assert (await client.async_get_settings())["auto_power_off"] == "Off"


async def test_auto_power_off_unsupported(client, device) -> None:
    device.state["auto_off"] = None
    assert (await client.async_get_settings())["auto_power_off"] is None


def test_clean_text_is_safe_to_show() -> None:
    assert clean_text("a\x00b\x07c") == "abc"
    assert clean_text("a&#7;b&#27;c") == "abc"  # controls hidden in entities
    assert clean_text("one\ntwo\t  three\r\n") == "one two three"
    assert clean_text("ab\u202ecd\u200bef\ufeff\u2066gh") == "abcdefgh"  # hidden direction marks
    assert clean_text("x" * 500) == "x" * 200
    assert clean_text("x" * 20, limit=5) == "xxxxx"
    assert clean_text("&lt;b&gt;bold&lt;/b&gt;") == "<b>bold</b>"  # shown as text, never markup


async def test_browse_text_is_cleaned(client, device, monkeypatch) -> None:
    monkeypatch.setattr(
        fd,
        "LIST_INFO",
        fd.LIST_INFO.replace("<Menu_Name>Stations</Menu_Name>", "<Menu_Name>Sta\u202etions&amp;#7;</Menu_Name>")
        .replace("<Txt>Station A</Txt>", "<Txt>  Station\n\u200bA " + "z" * 300 + "</Txt>"),
    )
    info = await client.async_get_list_info()
    assert info["menu_name"] == "Stations"
    assert info["items"][1]["title"].startswith("Station A zzz")
    assert len(info["items"][1]["title"]) == 200
