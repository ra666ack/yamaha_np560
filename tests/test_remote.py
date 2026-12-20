"""Tests for the remote control keys (remote platform)."""

from __future__ import annotations

import pytest
from homeassistant.components.remote import (
    ATTR_COMMAND,
    ATTR_DELAY_SECS,
    ATTR_NUM_REPEATS,
    SERVICE_SEND_COMMAND,
)
from homeassistant.components.remote import (
    DOMAIN as REMOTE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.yamaha_np560.api import NetworkPlayerApiClient
from custom_components.yamaha_np560.const import (
    REMOTE_ADDRESS,
    REMOTE_KEYS,
    remote_code,
    remote_label,
)

from .conftest import HOST, refresh

ENTITY = "remote.living_room_remote_control"
PATH = ("System", "Misc", "Remote_Signal", "Receive", "Code")


def codes_sent(device) -> list[str]:
    return [text for key, text in device.puts if key == PATH]


async def send(hass: HomeAssistant, command: list[str], **data) -> None:
    await hass.services.async_call(
        REMOTE,
        SERVICE_SEND_COMMAND,
        {ATTR_ENTITY_ID: ENTITY, ATTR_COMMAND: command, **data},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def test_codes_match_the_measured_remote() -> None:
    # Values measured on the real remote (NEC, address 0x78).
    assert REMOTE_ADDRESS == 0x78
    assert remote_code("eject") == "788700FF"
    assert remote_code("dimmer") == "7887BA45"
    assert remote_code("volume_up") == "78871EE1"
    assert remote_code("net") == "78872AD5"


def test_key_table_is_complete_and_consistent() -> None:
    assert len(REMOTE_KEYS) == 43
    assert len(set(REMOTE_KEYS.values())) == 43  # no command twice
    for name, command in REMOTE_KEYS.items():
        code = remote_code(name)
        assert code is not None and len(code) == 8
        # address, ~address, command, ~command
        assert int(code[0:2], 16) ^ int(code[2:4], 16) == 0xFF
        assert int(code[4:6], 16) == command
        assert int(code[4:6], 16) ^ int(code[6:8], 16) == 0xFF


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Volume Up", "volume_up"),
        ("CD", "cd"),
        ("input_cd", "cd"),
        ("Input USB", "usb"),
        ("  memory ", "memory"),
        ("previous", "left"),
        ("Next", "right"),
    ],
)
def test_key_names_are_forgiving(name: str, expected: str) -> None:
    assert remote_code(name) == remote_code(expected)


def test_unknown_key_has_no_code() -> None:
    assert remote_code("nonsense") is None
    assert remote_code("") is None


async def test_send_one_key(hass: HomeAssistant, integration, device) -> None:
    await send(hass, ["dimmer"])
    assert codes_sent(device) == ["7887BA45"]


async def test_send_several_keys_and_repeats(
    hass: HomeAssistant, integration, device
) -> None:
    await send(hass, ["option", "down"], **{ATTR_NUM_REPEATS: 2, ATTR_DELAY_SECS: 0})
    assert codes_sent(device) == [
        remote_code("option"),
        remote_code("down"),
        remote_code("option"),
        remote_code("down"),
    ]


async def test_unknown_key_sends_nothing(
    hass: HomeAssistant, integration, device
) -> None:
    with pytest.raises(HomeAssistantError):
        await send(hass, ["dimmer", "nonsense"])
    assert codes_sent(device) == []


async def test_device_error_is_reported(
    hass: HomeAssistant, integration, device
) -> None:
    device.rc_paths[PATH] = "3"
    with pytest.raises(HomeAssistantError):
        await send(hass, ["dimmer"])


async def test_state_follows_power(hass: HomeAssistant, integration, device) -> None:
    assert hass.states.get(ENTITY).state == STATE_ON
    await hass.services.async_call(
        REMOTE, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: ENTITY}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["power"] == "Standby"
    await refresh(hass, integration)
    assert hass.states.get(ENTITY).state == STATE_OFF
    await hass.services.async_call(
        REMOTE, SERVICE_TURN_ON, {ATTR_ENTITY_ID: ENTITY}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.state["power"] == "On"


async def test_works_in_standby(hass: HomeAssistant, integration, device) -> None:
    """The remote stays usable in standby (the standby key must be able to wake)."""
    device.state["power"] = "Standby"
    await refresh(hass, integration)
    await send(hass, ["standby"])
    assert codes_sent(device) == [remote_code("standby")]


async def test_api_sends_the_signal(hass: HomeAssistant, device) -> None:
    api_client = NetworkPlayerApiClient(HOST, async_get_clientsession(hass))
    await api_client.send_remote_signal("788700FF")
    assert codes_sent(device) == ["788700FF"]


async def test_key_buttons_send_their_code(
    hass: HomeAssistant, integration, device
) -> None:
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: "button.living_room_remote_control_dimmer"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert codes_sent(device) == ["7887BA45"]


async def test_every_key_has_a_button(hass: HomeAssistant, integration) -> None:
    registry = er.async_get(hass)
    buttons = [
        e
        for e in er.async_entries_for_config_entry(registry, integration.entry_id)
        if e.unique_id.startswith(f"{integration.entry_id}_remote_key_")
    ]
    assert len(buttons) == len(REMOTE_KEYS) == 43
    assert hass.states.get("button.living_room_remote_control_cd") is not None
    assert hass.states.get("button.living_room_remote_control_play_pause") is not None
    assert hass.states.get("button.living_room_remote_control_left_previous") is not None


async def test_remote_group_is_its_own_device(
    hass: HomeAssistant, integration
) -> None:
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    remote_entry = entities.async_get(ENTITY)
    button_entry = entities.async_get("button.living_room_remote_control_home")
    assert remote_entry and button_entry
    assert remote_entry.device_id == button_entry.device_id
    group = devices.async_get(remote_entry.device_id)
    assert group is not None and group.name == "Living Room Remote control"
    # The group hangs below the player itself.
    player = devices.async_get(group.via_device_id)
    assert player is not None and player.name == "Living Room"
    assert (
        entities.async_get("media_player.living_room").device_id == player.id
    )


def test_labels() -> None:
    assert remote_label("cd") == "CD"
    assert remote_label("net") == "Net"
    assert remote_label("play_pause") == "Play/Pause"
    assert remote_label("tuning_up") == "Tuning Up"
    assert remote_label("0") == "0"
