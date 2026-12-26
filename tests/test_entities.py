"""Tests for select, number, switch, button, time, binary sensor and diagnostics."""

from __future__ import annotations

from datetime import time

import pytest
from homeassistant.components.button import DOMAIN as BUTTON, SERVICE_PRESS
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER,
    SERVICE_SET_VALUE as NUMBER_SET,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.switch import (
    DOMAIN as SWITCH,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.components.text import DOMAIN as TEXT, SERVICE_SET_VALUE as TEXT_SET
from homeassistant.components.time import DOMAIN as TIME, SERVICE_SET_VALUE as TIME_SET
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TIME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import mock_restore_cache

from . import fake_device as fd
from .conftest import put_keys, refresh


async def act(hass: HomeAssistant, domain: str, service: str, entity: str, **data) -> None:
    await hass.services.async_call(
        domain, service, {ATTR_ENTITY_ID: entity, **data}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
async def everything(hass: HomeAssistant, integration):
    """Integration with the disabled-by-default entities switched on."""
    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(registry, integration.entry_id):
        if entry.disabled_by:
            registry.async_update_entity(entry.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(integration.entry_id)
    await hass.async_block_till_done()
    return integration


def tuner(device, play=fd.FM_PLAY, band="FM") -> None:
    device.state.update(input="TUNER", play=play, band=band)


# ----------------------------------------------------------------- selects


async def test_select_values(hass: HomeAssistant, integration, device) -> None:
    assert hass.states.get("select.living_room_standby_mode").state == "Normal"
    assert hass.states.get("select.living_room_sleep_timer").state == "Off"
    assert hass.states.get("select.living_room_alarm_repeat").state == "One Time"
    assert hass.states.get("select.living_room_input").state == "Net Radio"
    assert hass.states.get("select.living_room_tuner_band").state == STATE_UNAVAILABLE
    assert hass.states.get("select.living_room_tuner_preset").state == STATE_UNAVAILABLE
    assert hass.states.get("select.living_room_repeat").state == "all"


async def test_select_auto_power_off(hass: HomeAssistant, integration, device) -> None:
    entity = "select.living_room_auto_power_off"
    assert hass.states.get(entity).state == "8 h"
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "2 h"})
    assert device.state["auto_off"] == "2 Hr"
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "Off"})
    assert device.state["auto_off"] == "Off"


async def test_select_standby_mode_notification(hass: HomeAssistant, integration, device) -> None:
    entity = "select.living_room_standby_mode"
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "Eco"})
    assert device.state["saving"] == "Eco"
    assert any(n["notification_id"].endswith("_eco_standby")
               for n in hass.data["persistent_notification"].values())
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "Normal"})
    assert not hass.data["persistent_notification"]


async def test_select_sleep_alarm_repeat(hass: HomeAssistant, integration, device) -> None:
    await act(hass, SELECT, SERVICE_SELECT_OPTION, "select.living_room_sleep_timer",
              **{ATTR_OPTION: "30 min"})
    assert ("System", "Power_Control", "Sleep") in put_keys(device)
    await act(hass, SELECT, SERVICE_SELECT_OPTION, "select.living_room_alarm_repeat",
              **{ATTR_OPTION: "Every Day"})
    assert device.state["timer_repeat"] == "Every"
    assert hass.states.get("select.living_room_alarm_repeat").state == "Every Day"


async def test_select_input(hass: HomeAssistant, integration, device) -> None:
    await act(hass, SELECT, SERVICE_SELECT_OPTION, "select.living_room_input",
              **{ATTR_OPTION: "Tuner DAB"})
    assert device.state["input"] == "TUNER" and device.state["band"] == "DAB"
    await act(hass, SELECT, SERVICE_SELECT_OPTION, "select.living_room_input",
              **{ATTR_OPTION: "CD"})
    assert hass.states.get("select.living_room_input").state == "CD"


async def test_select_tuner_band_and_presets(hass: HomeAssistant, integration, device) -> None:
    tuner(device)
    await refresh(hass, integration)
    band = "select.living_room_tuner_band"
    assert hass.states.get(band).state == "FM"
    preset = "select.living_room_tuner_preset"
    state = hass.states.get(preset)
    assert state.state == "3: 98.50 MHz"
    assert state.attributes["options"] == ["1: 95.40 MHz", "2: (empty)", "3: 98.50 MHz"]

    await act(hass, SELECT, SERVICE_SELECT_OPTION, preset, **{ATTR_OPTION: "1: 95.40 MHz"})
    assert device.state["preset"] == 1
    with pytest.raises(Exception):
        await act(hass, SELECT, SERVICE_SELECT_OPTION, preset, **{ATTR_OPTION: "bogus"})

    await act(hass, SELECT, SERVICE_SELECT_OPTION, band, **{ATTR_OPTION: "DAB"})
    assert device.state["band"] == "DAB"


async def test_preset_station_name_learned(hass: HomeAssistant, integration, device) -> None:
    preset = "select.living_room_tuner_preset"
    tuner(device)
    await refresh(hass, integration)
    # one sighting is not enough: RDS names arrive piece by piece
    assert hass.states.get(preset).state == "3: 98.50 MHz"
    await refresh(hass, integration)
    state = hass.states.get(preset)
    assert state.state == "3: RADIO X (98.50 MHz)"
    assert state.attributes["options"] == [
        "1: 95.40 MHz", "2: (empty)", "3: RADIO X (98.50 MHz)"
    ]
    assert integration.runtime_data._names == {"FM": {"3": {"freq": "98.50 MHz", "name": "RADIO X"}}}

    # the preset now holds another frequency: the old name must not stick to it
    integration.runtime_data._presets["FM"][3] = "101.30 MHz"
    assert integration.runtime_data._preset_labels()["FM"][3] == "101.30 MHz"


async def test_dab_presets_learned_when_player_lists_none(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The player answers with empty DAB slots: presets are learned while tuned."""
    monkeypatch.setattr(
        fd, "PRESETS_DAB", "<DAB><Preset_Sel_Item><Item_1></Item_1><Item_2></Item_2></Preset_Sel_Item></DAB>"
    )
    tuner(device, fd.DAB_PLAY, "DAB")
    preset = "select.living_room_tuner_preset"
    await refresh(hass, integration)
    state = hass.states.get(preset)
    assert state.state == "2: BBC R2 (5A • C221)"
    assert state.attributes["options"] == ["1: (empty)", "2: BBC R2 (5A • C221)"]
    assert integration.runtime_data._names == {
        "DAB": {"2": {"freq": "", "name": "BBC R2", "tune": "5A", "id": "C221"}}
    }


async def test_preset_select_offers_empty_slots(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing stored at all: the select is still there and every slot is listed."""
    monkeypatch.setattr(
        fd, "PRESETS_DAB", "<DAB>" + "<Preset_Sel_Item>"
        + "".join(f"<Item_{n}></Item_{n}>" for n in range(1, 31)) + "</Preset_Sel_Item></DAB>",
    )
    tuner(device, fd.DAB_PLAY, "DAB")
    device.state["preset"] = 7  # a slot the player lists as empty
    await refresh(hass, integration)
    preset = "select.living_room_tuner_preset"
    state = hass.states.get(preset)
    assert state.state != STATE_UNAVAILABLE
    assert len(state.attributes["options"]) == 30
    assert state.attributes["options"][4] == "5: (empty)"
    n = len(device.puts)
    await act(hass, SELECT, SERVICE_SELECT_OPTION, preset, **{ATTR_OPTION: "5: (empty)"})
    assert len(device.puts) == n and device.state["preset"] == 7  # nothing sent


async def test_presets_read_when_band_changes(hass: HomeAssistant, integration, device) -> None:
    tuner(device)
    await refresh(hass, integration)
    reads = [k for c, k in device.requests if k[-1] == "Preset_Sel_Item"]
    tuner(device, fd.DAB_PLAY, "DAB")
    await refresh(hass, integration)
    after = [k for c, k in device.requests if k[-1] == "Preset_Sel_Item"]
    assert len(after) == len(reads) + 1 and after[-1][3] == "DAB"


async def test_preset_station_name_learned_dab(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        fd, "PRESETS_DAB",
        "<DAB><Preset_Sel_Item><Item_2>2 : ID110</Item_2></Preset_Sel_Item></DAB>",
    )
    tuner(device, fd.DAB_PLAY, "DAB")
    preset = "select.living_room_tuner_preset"
    await refresh(hass, integration)
    assert hass.states.get(preset).state == "2: ID110"
    await refresh(hass, integration)
    assert hass.states.get(preset).state == "2: BBC R2 (5A • C221)"


async def test_preset_station_name_dab_other_frequency(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        fd, "PRESETS_DAB",
        "<DAB><Preset_Sel_Item><Item_2>2 : DAB 178.35 MHz</Item_2></Preset_Sel_Item></DAB>",
    )
    tuner(device, fd.DAB_PLAY, "DAB")
    for _ in range(3):
        await refresh(hass, integration)
    assert integration.runtime_data._names == {}


async def test_preset_station_name_not_repeated_in_label(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        fd, "PRESETS_DAB",
        "<DAB><Preset_Sel_Item><Item_2>2 : DAB BBC R2</Item_2></Preset_Sel_Item></DAB>",
    )
    tuner(device, fd.DAB_PLAY, "DAB")
    for _ in range(3):
        await refresh(hass, integration)
    assert hass.states.get("select.living_room_tuner_preset").state == "2: BBC R2 (5A • C221)"


async def test_preset_station_name_needs_matching_frequency(
    hass: HomeAssistant, integration, device
) -> None:
    tuner(device)
    device.state["fm_freq"] = 9640  # tuned away from preset 3 (98.50 MHz)
    for _ in range(3):
        await refresh(hass, integration)
    assert integration.runtime_data._names == {}
    assert hass.states.get("select.living_room_tuner_preset").state == "unknown"


async def test_preset_select_invalid_option_direct(hass: HomeAssistant, integration, device) -> None:
    tuner(device)
    await refresh(hass, integration)
    entity = hass.data[SELECT].get_entity("select.living_room_tuner_preset")
    with pytest.raises(HomeAssistantError) as err:
        await entity.async_select_option("x: y")
    assert err.value.translation_key == "invalid_preset"
    # a preset slot that holds no station
    integration.runtime_data.data["play"]["preset"] = "9"
    assert entity.current_option is None
    integration.runtime_data.data["play"]["preset"] = "-"
    assert entity.current_option is None


async def test_repeat_select(hass: HomeAssistant, integration, device) -> None:
    device.state.update(input="SERVER", play=fd.PLAYER_PLAY)  # repeat all
    await refresh(hass, integration)
    entity = "select.living_room_repeat"
    assert hass.states.get(entity).state == "all"
    n = len(device.puts)
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "all"})
    assert len(device.puts) == n
    await act(hass, SELECT, SERVICE_SELECT_OPTION, entity, **{ATTR_OPTION: "off"})
    assert len(device.puts) > n


async def test_alarm_locked_in_standby(hass: HomeAssistant, integration, device) -> None:
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    # values stay visible...
    assert hass.states.get("select.living_room_alarm_repeat").state == "One Time"
    assert hass.states.get("time.living_room_alarm_time").state == "06:30:00"
    assert hass.states.get("switch.living_room_alarm").state == "off"
    assert hass.states.get("number.living_room_alarm_volume").state == "25"
    # ...but changing them is refused
    for domain, service, entity, data in (
        (SELECT, SERVICE_SELECT_OPTION, "select.living_room_alarm_repeat", {ATTR_OPTION: "Every Day"}),
        (TIME, TIME_SET, "time.living_room_alarm_time", {ATTR_TIME: "07:00:00"}),
        (SWITCH, SERVICE_TURN_ON, "switch.living_room_alarm", {}),
        (SWITCH, SERVICE_TURN_OFF, "switch.living_room_alarm", {}),
        (NUMBER, NUMBER_SET, "number.living_room_alarm_volume", {ATTR_VALUE: 10}),
    ):
        with pytest.raises(HomeAssistantError) as err:
            await act(hass, domain, service, entity, **data)
        assert err.value.translation_key == "power_on_required"
    assert hass.states.get("select.living_room_standby_mode").state == STATE_UNAVAILABLE
    assert hass.states.get("select.living_room_input").state == STATE_UNAVAILABLE


# ----------------------------------------------------------------- numbers


async def test_numbers(hass: HomeAssistant, integration, device) -> None:
    assert hass.states.get("number.living_room_equalizer_low").state == "1"
    assert hass.states.get("number.living_room_balance").state == "2"
    assert hass.states.get("number.living_room_display_dimmer").state == "1"  # inverted 3+0-2
    state = hass.states.get("number.living_room_balance")
    assert (state.attributes["min"], state.attributes["max"]) == (-10, 10)

    for name, value in (("low", 4), ("mid", -3), ("high", 2)):
        await act(hass, NUMBER, NUMBER_SET, f"number.living_room_equalizer_{name}",
                  **{ATTR_VALUE: value})
        assert device.state[f"eq_{name}"] == value
    await act(hass, NUMBER, NUMBER_SET, "number.living_room_balance", **{ATTR_VALUE: -4})
    assert device.state["balance"] == -4
    await act(hass, NUMBER, NUMBER_SET, "number.living_room_display_dimmer", **{ATTR_VALUE: 3})
    assert device.state["dimmer"] == 0
    assert hass.states.get("number.living_room_display_dimmer").state == "3"


async def test_alarm_volume(hass: HomeAssistant, integration, device) -> None:
    await act(hass, NUMBER, NUMBER_SET, "number.living_room_alarm_volume", **{ATTR_VALUE: 50})
    assert device.state["timer_volume"] == 30
    await act(hass, TIME, TIME_SET, "time.living_room_alarm_time", **{ATTR_TIME: "07:45:00"})
    assert device.state["timer_start"] == "07:45"
    assert hass.states.get("time.living_room_alarm_time").state == "07:45:00"


async def test_volume_number_and_icons(hass: HomeAssistant, everything, device) -> None:
    entity = "number.living_room_volume"
    assert hass.states.get(entity).state == "33"
    for value in (0, 20, 50, 90):
        await act(hass, NUMBER, NUMBER_SET, entity, **{ATTR_VALUE: value})
    assert device.state["volume"] == 54
    ent = hass.data[NUMBER].get_entity(entity)
    assert ent.icon == "mdi:volume-high"
    ent.coordinator.data["mute"] = "on"
    assert ent.icon == "mdi:volume-mute"
    alarm = hass.data[NUMBER].get_entity("number.living_room_alarm_volume")
    assert alarm.icon == "mdi:volume-low"
    ent.coordinator.data["volume"] = None
    assert ent.native_value is None
    ent.coordinator.data["timer_volume"] = None
    assert alarm.native_value is None


async def test_fm_frequency(hass: HomeAssistant, integration, device) -> None:
    entity = "number.living_room_fm_frequency"
    assert hass.states.get(entity).state == STATE_UNAVAILABLE
    tuner(device)
    await refresh(hass, integration)
    state = hass.states.get(entity)
    assert float(state.state) == 98.5
    assert state.attributes["min"] == 87.5 and state.attributes["step"] == 0.05
    await act(hass, NUMBER, NUMBER_SET, entity, **{ATTR_VALUE: 101.25})
    assert device.state["fm_freq"] == 10125
    ent = hass.data[NUMBER].get_entity(entity)
    integration.runtime_data.data["tuner_config"] = {}
    assert (ent.native_min_value, ent.native_max_value, ent.native_step) == (87.5, 108.0, 0.05)
    integration.runtime_data.data["play"]["band"] = "DAB"
    assert ent.native_value is None


async def test_dimmer_without_value(hass: HomeAssistant, integration, device) -> None:
    ent = hass.data[NUMBER].get_entity("number.living_room_display_dimmer")
    integration.runtime_data.data["dimmer"] = None
    assert ent.native_value is None
    integration.runtime_data.data["ranges"] = {}
    assert (ent.native_min_value, ent.native_max_value) == (1, 3)


# ---------------------------------------------------------------- switches


async def test_switches(hass: HomeAssistant, everything, device) -> None:
    await act(hass, SWITCH, SERVICE_TURN_OFF, "switch.living_room_power")
    assert device.state["power"] == "Standby"
    await act(hass, SWITCH, SERVICE_TURN_ON, "switch.living_room_power")
    assert device.state["power"] == "On"
    assert hass.states.get("switch.living_room_power").state == "on"

    await act(hass, SWITCH, SERVICE_TURN_ON, "switch.living_room_mute")
    assert device.state["mute"] == "On"
    await act(hass, SWITCH, SERVICE_TURN_OFF, "switch.living_room_mute")
    assert device.state["mute"] == "Off"

    await act(hass, SWITCH, SERVICE_TURN_OFF, "switch.living_room_enhancer")
    assert device.state["enhancer"] == "Off"
    await act(hass, SWITCH, SERVICE_TURN_ON, "switch.living_room_enhancer")
    assert device.state["enhancer"] == "On"

    await act(hass, SWITCH, SERVICE_TURN_ON, "switch.living_room_alarm")
    assert device.state["timer_mode"] == "On"
    await act(hass, SWITCH, SERVICE_TURN_OFF, "switch.living_room_alarm")
    assert device.state["timer_mode"] == "Off"


async def test_shuffle_switch(hass: HomeAssistant, integration, device) -> None:
    entity = "switch.living_room_shuffle"
    device.state["play"] = fd.NETRADIO_PLAY
    await refresh(hass, integration)
    assert hass.states.get(entity).state == STATE_UNAVAILABLE
    device.state.update(input="SERVER", play=fd.PLAYER_PLAY)
    await refresh(hass, integration)
    assert hass.states.get(entity).state == "on"
    n = len(device.puts)
    await act(hass, SWITCH, SERVICE_TURN_ON, entity)
    assert len(device.puts) == n
    await act(hass, SWITCH, SERVICE_TURN_OFF, entity)
    assert len(device.puts) == n + 1


async def test_auto_clock_switch_and_power_on_sync(
    hass: HomeAssistant, integration, device
) -> None:
    entity = "switch.living_room_auto_clock_update"
    assert hass.states.get(entity).state == "off"
    await act(hass, SWITCH, SERVICE_TURN_ON, entity)
    assert integration.runtime_data.auto_clock is True
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    assert ("System", "Misc", "Clock", "Param") not in put_keys(device)
    device.state["power"] = "On"
    await refresh(hass, integration)
    assert ("System", "Misc", "Clock", "Param") in put_keys(device)
    await act(hass, SWITCH, SERVICE_TURN_OFF, entity)
    assert integration.runtime_data.auto_clock is False


async def test_auto_clock_restores_state(hass: HomeAssistant, entry, device) -> None:
    mock_restore_cache(hass, [State("switch.living_room_auto_clock_update", "on")])
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.auto_clock is True
    assert hass.states.get("switch.living_room_auto_clock_update").state == "on"


async def test_auto_clock_failure_is_logged(
    hass: HomeAssistant, integration, device, caplog
) -> None:
    integration.runtime_data.auto_clock = True
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    device.state["power"] = "On"
    device.rc_paths[("System", "Misc", "Clock", "Param")] = "5"
    await refresh(hass, integration)
    assert "Automatic clock update failed" in caplog.text


# ----------------------------------------------------------------- buttons


async def test_buttons_player_source(hass: HomeAssistant, everything, device) -> None:
    device.state.update(input="SERVER", play=fd.PLAYER_PLAY)
    await refresh(hass, everything)
    for name in ("play", "pause", "stop", "previous_track", "next_track", "rewind", "fast_forward"):
        await act(hass, BUTTON, SERVICE_PRESS, f"button.living_room_{name}")
    values = [v for k, v in device.puts if k == ("Player", "Play_Control", "Playback")]
    assert values == [
        "Play", "Pause", "Stop", "Prev", "Next",
        "Fast_Reverse_Start", "Fast_Reverse_End", "Fast_Forward_Start", "Fast_Forward_End",
    ]
    assert hass.states.get("button.living_room_tuner_search_up").state == STATE_UNAVAILABLE


async def test_buttons_tuner(hass: HomeAssistant, everything, device) -> None:
    tuner(device)
    await refresh(hass, everything)
    assert hass.states.get("button.living_room_play").state == STATE_UNAVAILABLE
    for name in ("tuner_search_up", "tuner_search_down", "fast_forward", "rewind",
                 "next_track", "previous_track"):
        await act(hass, BUTTON, SERVICE_PRESS, f"button.living_room_{name}")
    keys = put_keys(device)
    assert keys.count(("Tuner", "Play_Control", "Tuning", "FM", "Freq")) >= 4
    assert ("Tuner", "Play_Control", "Preset", "FM", "Preset_Sel") in keys

    tuner(device, fd.DAB_PLAY, "DAB")
    await refresh(hass, everything)
    await act(hass, BUTTON, SERVICE_PRESS, "button.living_room_tuner_search_up")
    assert ("Tuner", "Play_Control", "Service") in put_keys(device)


async def test_buttons_misc(hass: HomeAssistant, everything, device) -> None:
    await act(hass, BUTTON, SERVICE_PRESS, "button.living_room_cd_tray")
    assert ("System", "Misc", "Tray") in put_keys(device)
    await act(hass, BUTTON, SERVICE_PRESS, "button.living_room_clock_update")
    assert ("System", "Misc", "Clock", "Param") in put_keys(device)
    await act(hass, BUTTON, SERVICE_PRESS, "button.living_room_volume_plus")
    await act(hass, BUTTON, SERVICE_PRESS, "button.living_room_volume_minus")
    values = [v for k, v in device.puts if k == ("System", "Volume", "Lvl")]
    assert values == ["21", "20"]  # one step up from 20, then one down


async def test_clock_button_in_standby(hass: HomeAssistant, integration, device) -> None:
    entity = hass.data[BUTTON].get_entity("button.living_room_clock_update")
    integration.runtime_data.data["power"] = "standby"
    with pytest.raises(HomeAssistantError) as err:
        await entity.async_press()
    assert err.value.translation_key == "power_on_for_clock"


# ----------------------------------------------------------- binary sensor


async def test_firmware_binary_sensor(hass: HomeAssistant, entry, device) -> None:
    device.state["update"] = "Available"
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("binary_sensor.living_room_firmware_update")
    assert state.state == "on"
    assert state.attributes["status"] == "available"
    device.state["power"] = "Standby"
    await refresh(hass, entry)
    assert hass.states.get("binary_sensor.living_room_firmware_update").state == "on"


# ------------------------------------------------------------- diagnostics


async def test_diagnostics(hass: HomeAssistant, integration, hass_client) -> None:
    from custom_components.yamaha_np560.diagnostics import async_get_config_entry_diagnostics

    result = await async_get_config_entry_diagnostics(hass, integration)
    assert result["entry"]["data"]["host"] == "**REDACTED**"
    assert result["data"]["serial_number"] == "**REDACTED**"
    assert result["data"]["mac_address"] == "**REDACTED**"
    assert result["data"]["mac_filter_addresses"] == "**REDACTED**"
    assert result["data"]["network_name"] == "Living Room"  # not sensitive, not redacted
    assert result["data"]["model_name"] == "CRX-N560D"
    assert result["last_update_success"] is True


async def test_integration_disabled_entities_are_enabled(hass: HomeAssistant, integration) -> None:
    registry = er.async_get(hass)
    power = "switch.living_room_power"
    registry.async_update_entity(power, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
    mute = "switch.living_room_mute"
    registry.async_update_entity(mute, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.config_entries.async_reload(integration.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(power).disabled_by is None
    assert registry.async_get(mute).disabled_by is er.RegistryEntryDisabler.USER


def volume_puts(device) -> list[int]:
    return [int(v) for k, v in device.puts if k == ("System", "Volume", "Lvl")]


async def test_volume_changes_in_steps(hass: HomeAssistant, everything, device) -> None:
    entity = "number.living_room_volume"
    await act(hass, NUMBER, NUMBER_SET, entity, **{ATTR_VALUE: 100})  # 20 -> 60
    values = volume_puts(device)
    assert values[-1] == 60 and len(values) == 40
    assert values == sorted(values) and all(b - a == 1 for a, b in zip([20] + values, values))
    device.puts.clear()
    await act(hass, NUMBER, NUMBER_SET, entity, **{ATTR_VALUE: 0})  # 60 -> 0
    values = volume_puts(device)
    assert values[-1] == 0 and values == sorted(values, reverse=True)
    device.puts.clear()
    await act(hass, NUMBER, NUMBER_SET, entity, **{ATTR_VALUE: 2 / 60 * 100})
    assert volume_puts(device) == [1, 2]  # small change: one unit at a time


async def test_volume_can_change_while_stepping(
    hass: HomeAssistant, everything, device
) -> None:
    coordinator = everything.runtime_data
    await coordinator.async_set_volume(50)  # first step is sent, the rest runs behind
    assert coordinator._volume_busy
    first = volume_puts(device)
    assert first and first[-1] < 50
    await coordinator.async_set_volume(10)  # new target while the first is under way
    await coordinator.async_change_volume(1)  # relative to the target: 11
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["volume"] == 11
    assert not coordinator._volume_busy


async def test_volume_buttons_add_up(hass: HomeAssistant, everything, device) -> None:
    for _ in range(3):
        await hass.services.async_call(
            BUTTON, SERVICE_PRESS,
            {ATTR_ENTITY_ID: "button.living_room_volume_plus"}, blocking=True,
        )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["volume"] == 23


async def test_volume_stays_in_range(hass: HomeAssistant, everything, device) -> None:
    coordinator = everything.runtime_data
    await coordinator.async_set_volume(500)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["volume"] == coordinator.volume_max
    await coordinator.async_set_volume(-5)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["volume"] == 0


async def test_dab_label_converts_stored_frequency(
    hass: HomeAssistant, integration, device
) -> None:
    from custom_components.yamaha_np560.coordinator import (
        NetworkPlayerDataUpdateCoordinator as C,
    )

    entry = {"freq": "", "name": "BBC R2", "tune": "174.928 MHz", "id": "C221"}
    assert C._labelled("DAB", "", entry) == "BBC R2 (5A • C221)"


async def test_preset_can_be_selected_again_after_tuning_away(
    hass: HomeAssistant, integration, device
) -> None:
    preset = "select.living_room_tuner_preset"
    tuner(device)
    await refresh(hass, integration)
    assert hass.states.get(preset).state == "3: 98.50 MHz"
    # The tuner left the preset's frequency: nothing is selected, so 3 can be picked.
    device.state["fm_freq"] = 10110
    await refresh(hass, integration)
    assert hass.states.get(preset).state == "unknown"
    device.puts.clear()
    await act(hass, SELECT, SERVICE_SELECT_OPTION, preset, **{ATTR_OPTION: "3: 98.50 MHz"})
    assert device.state["preset"] == 3
    assert any("Preset" in key for key, _ in device.puts)
    assert hass.states.get(preset).state == "3: 98.50 MHz"  # shown at once


def _empty_dab_presets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fd, "PRESETS_DAB", "<DAB><Preset_Sel_Item><Item_1></Item_1><Item_2></Item_2></Preset_Sel_Item></DAB>"
    )


async def test_dab_other_station_of_channel_frees_preset(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same channel, other station: preset 2 is no longer shown, nor overwritten."""
    _empty_dab_presets(monkeypatch)
    preset = "select.living_room_tuner_preset"
    tuner(device, fd.DAB_PLAY, "DAB")
    for _ in range(5):
        await refresh(hass, integration)
    assert hass.states.get(preset).state == "2: BBC R2 (5A • C221)"
    other = fd.DAB_PLAY.replace("<ID>C221</ID>", "<ID>C222</ID>").replace("BBC R2", "BBC R3")
    tuner(device, other, "DAB")  # the player still reports preset 2
    for _ in range(5):
        await refresh(hass, integration)
    assert hass.states.get(preset).state == "unknown"
    assert integration.runtime_data._names["DAB"]["2"]["id"] == "C221"
    device.puts.clear()
    await act(hass, SELECT, SERVICE_SELECT_OPTION, preset, **{ATTR_OPTION: "2: BBC R2 (5A • C221)"})
    assert any("Preset" in key for key, _ in device.puts)
    assert hass.states.get(preset).state == "2: BBC R2 (5A • C221)"  # shown at once


async def test_dab_preset_relearned_when_preset_changes(
    hass: HomeAssistant, integration, device, monkeypatch: pytest.MonkeyPatch
) -> None:
    _empty_dab_presets(monkeypatch)
    tuner(device, fd.DAB_PLAY, "DAB")
    for _ in range(3):
        await refresh(hass, integration)
    other = (
        fd.DAB_PLAY.replace("<ID>C221</ID>", "<ID>C222</ID>")
        .replace("BBC R2", "BBC R3")
        .replace("<Preset_Sel>2</Preset_Sel>", "<Preset_Sel>1</Preset_Sel>")
    )
    tuner(device, other, "DAB")  # preset 1 selected on the player
    for _ in range(3):
        await refresh(hass, integration)
    names = integration.runtime_data._names["DAB"]
    assert names["1"]["id"] == "C222" and names["2"]["id"] == "C221"
    back = fd.DAB_PLAY.replace("BBC R2", "BBC R2 new").replace("<ID>C221</ID>", "<ID>C230</ID>")
    tuner(device, back, "DAB")  # preset 2 selected again, now holding another station
    for _ in range(3):
        await refresh(hass, integration)
    assert integration.runtime_data._names["DAB"]["2"]["id"] == "C230"


async def test_diagnostic_sensors(hass: HomeAssistant, integration, device) -> None:
    expected = {
        "ip_address": "192.168.1.50",
        "subnet_mask": "255.255.255.0",
        "default_gateway": "192.168.1.1",
        "dns_server_1": "1.1.1.1",
        "dns_server_2": "8.8.8.8",
        "mac_address": "AA:BB:CC:DD:EE:FF",
        "network_name": "Living Room",
        "udn": "1234",
        "upc": "0001",
        "dhcp": "Off",
        "destination": "BG",
        "mac_filter_mode": "Off",
        "mac_filter_addresses": "AA:BB:CC:DD:EE:FF",
    }
    registry = er.async_get(hass)
    for key, value in expected.items():
        entity_id = f"sensor.living_room_{key}"
        assert hass.states.get(entity_id).state == value, key
        assert registry.async_get(entity_id).entity_category == "diagnostic"
    for key in ("model_name", "firmware_version", "serial_number"):
        assert registry.async_get_entity_id("sensor", "yamaha_np560", f"{integration.entry_id}_{key}")


# ----------------------------------------------------------------- text


async def test_network_name_text(hass: HomeAssistant, integration, device) -> None:
    entity = "text.living_room_network_name"
    state = hass.states.get(entity)
    assert state.state == "Living Room"
    assert er.async_get(hass).async_get(entity).entity_category == "config"
    await act(hass, TEXT, TEXT_SET, entity, **{ATTR_VALUE: "Yamaha SZ"})
    assert put_keys(device)[-1] == ("System", "Misc", "Network", "Network_Name")
    assert dict(device.puts)[("System", "Misc", "Network", "Network_Name")] == "Yamaha SZ"
    # Optimistic: the new value shows immediately, without waiting on a refresh.
    assert hass.states.get(entity).state == "Yamaha SZ"
