"""Tests for the remote control keys (buttons and the send_remote_keys action)."""

from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.yamaha_np560.api import NetworkPlayerApiClient
from custom_components.yamaha_np560.const import (
    DOMAIN,
    REMOTE_ADDRESS,
    REMOTE_KEYS,
    remote_code,
    remote_label,
)

from .conftest import HOST

PLAYER = "media_player.living_room"
PATH = ("System", "Misc", "Remote_Signal", "Receive", "Code")


def codes_sent(device) -> list[str]:
    return [text for key, text in device.puts if key == PATH]


async def send(hass: HomeAssistant, keys, **data) -> None:
    await hass.services.async_call(
        DOMAIN,
        "send_remote_keys",
        {ATTR_ENTITY_ID: PLAYER, "keys": keys, **data},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def test_codes_match_the_measured_remote() -> None:
    # Values measured on the real remote (NEC, address 0x78).
    assert REMOTE_ADDRESS == 0x78
    assert remote_code("open_close") == "788700FF"
    assert remote_code("power") == "78870FF0"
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


def test_unknown_key_has_no_code() -> None:
    assert remote_code("nonsense") is None
    assert remote_code("") is None


def test_labels() -> None:
    assert remote_label("cd") == "CD"
    assert remote_label("net") == "Net"
    assert remote_label("open_close") == "Open/Close"
    assert remote_label("power") == "Power"
    assert remote_label("play_pause") == "Play/Pause"
    assert remote_label("tuning_up") == "Tuning Up"
    assert remote_label("0") == "0"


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
    for name in ("cd", "power", "open_close", "play_pause", "left_previous"):
        assert hass.states.get(f"button.living_room_remote_control_{name}")
    # No on/off entity for the remote: only buttons and the action.
    assert not hass.states.async_entity_ids("remote")


async def test_remote_group_is_its_own_device(
    hass: HomeAssistant, integration
) -> None:
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    button_entry = entities.async_get("button.living_room_remote_control_home")
    assert button_entry
    group = devices.async_get(button_entry.device_id)
    assert group is not None and group.name == "Living Room Remote control"
    # The group hangs below the player itself.
    player = devices.async_get(group.via_device_id)
    assert player is not None and player.name == "Living Room"
    assert entities.async_get(PLAYER).device_id == player.id


async def test_send_one_key(hass: HomeAssistant, integration, device) -> None:
    await send(hass, ["dimmer"])
    assert codes_sent(device) == ["7887BA45"]


async def test_send_several_keys_and_repeats(
    hass: HomeAssistant, integration, device
) -> None:
    await send(hass, ["option", "down"], repeat=2, delay=0)
    assert codes_sent(device) == [
        remote_code("option"),
        remote_code("down"),
        remote_code("option"),
        remote_code("down"),
    ]


async def test_key_names_are_forgiving(
    hass: HomeAssistant, integration, device
) -> None:
    await send(hass, ["Open/Close".replace("/", "_"), " Play-Pause ", "CD"], delay=0)
    assert codes_sent(device) == [
        remote_code("open_close"),
        remote_code("play_pause"),
        remote_code("cd"),
    ]


async def test_unknown_key_sends_nothing(
    hass: HomeAssistant, integration, device
) -> None:
    with pytest.raises(vol.Invalid):
        await send(hass, ["dimmer", "nonsense"])
    assert codes_sent(device) == []


async def test_works_in_standby(hass: HomeAssistant, integration, device) -> None:
    """The keys stay usable in standby (the power key must be able to wake)."""
    device.state["power"] = "Standby"
    await send(hass, ["power"])
    assert codes_sent(device) == [remote_code("power")]


async def test_api_sends_the_signal(hass: HomeAssistant, device) -> None:
    api_client = NetworkPlayerApiClient(HOST, async_get_clientsession(hass))
    await api_client.send_remote_signal("788700FF")
    assert codes_sent(device) == ["788700FF"]


async def test_entities_of_version_1_0_13_are_removed(
    hass: HomeAssistant, entry, device
) -> None:
    """The remote entity and renamed key buttons of earlier versions are cleaned up."""
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old_remote = registry.async_get_or_create(
        "remote", DOMAIN, f"{entry.entry_id}_remote", config_entry=entry
    )
    old_button = registry.async_get_or_create(
        "button", DOMAIN, f"{entry.entry_id}_remote_key_standby", config_entry=entry
    )
    kept = registry.async_get_or_create(
        "button", DOMAIN, f"{entry.entry_id}_remote_key_power", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old_remote.entity_id) is None
    assert registry.async_get(old_button.entity_id) is None
    assert registry.async_get(kept.entity_id) is not None
    await hass.config_entries.async_unload(entry.entry_id)
