"""Remote platform for the Yamaha NP560: send the keys of the Yamaha remote control."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from homeassistant.components.remote import (
    ATTR_DELAY_SECS,
    ATTR_NUM_REPEATS,
    DEFAULT_DELAY_SECS,
    RemoteEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, remote_code
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry
from .entity import NetworkPlayerEntity, remote_device_info

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: YamahaNP560ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([YamahaRemote(entry.runtime_data)])


class YamahaRemote(NetworkPlayerEntity, RemoteEntity):
    """The keys of the player's own remote control (ZG70420) as a remote entity.

    Use ``remote.send_command`` with key names such as ``dimmer``, ``memory``,
    ``option``, ``up``, ``enter``, ``return``, ``input_cd``, ``tuning_up`` or
    ``preset_down``.
    """

    _attr_name = None  # the entity carries the name of the "Remote control" device

    def __init__(self, coordinator: NetworkPlayerDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "remote")
        self._attr_device_info = remote_device_info(coordinator)

    @property
    def is_on(self) -> bool:
        return bool(self._value("power") == "on")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_power(True), refresh="basic"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(
            self.api.set_power(False), refresh="basic"
        )

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        """Send one or more keys, ``num_repeats`` times, ``delay_secs`` apart."""
        codes: list[str] = []
        for key in command:
            code = remote_code(key)
            if code is None:
                # Nothing is sent when one of the keys is unknown.
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_remote_key",
                    translation_placeholders={"key": str(key)},
                )
            codes.append(code)

        repeats = max(1, int(kwargs.get(ATTR_NUM_REPEATS, 1)))
        delay = max(0.0, float(kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS)))
        sequence = codes * repeats
        for index, code in enumerate(sequence):
            if index:
                await asyncio.sleep(delay)
            await self.coordinator.async_command(self.api.send_remote_signal(code))
        # Keys can change anything (volume, input, display): read the state back.
        await self.coordinator.async_request_refresh()
