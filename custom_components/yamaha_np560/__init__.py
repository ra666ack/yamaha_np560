"""The Yamaha NP560 integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.REMOTE,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]


async def async_setup_entry(hass: HomeAssistant, entry: YamahaNP560ConfigEntry) -> bool:
    """Set up Yamaha NP560 from a config entry."""
    coordinator = NetworkPlayerDataUpdateCoordinator(hass, entry)
    await coordinator.async_load_names()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # Entities that older versions disabled by default stay disabled in the registry
    # even though they are enabled by default now: switch them on (never touch
    # entities the user disabled).
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(entity.entity_id, disabled_by=None)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: YamahaNP560ConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: YamahaNP560ConfigEntry
) -> None:
    """Delete the station names learned for this entry."""
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.preset_names").async_remove()
