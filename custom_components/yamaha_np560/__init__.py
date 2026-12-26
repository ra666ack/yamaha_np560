"""The Yamaha NP560 integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN, REMOTE_KEYS
from .coordinator import NetworkPlayerDataUpdateCoordinator, YamahaNP560ConfigEntry

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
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

    _remove_stale_remote_entities(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _remove_stale_remote_entities(
    hass: HomeAssistant, entry: YamahaNP560ConfigEntry
) -> None:
    """Remove remote entities of earlier versions that no longer exist.

    Version 1.0.13 had a "Remote control" entity and buttons whose keys have been
    renamed since (``input_cd`` -> ``cd``, ``standby`` -> ``power``, ...).
    """
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_remote_key_"
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        stale_remote = (
            entity.domain == "remote" and entity.unique_id == f"{entry.entry_id}_remote"
        )
        stale_key = (
            entity.unique_id.startswith(prefix)
            and entity.unique_id[len(prefix) :] not in REMOTE_KEYS
        )
        if stale_remote or stale_key:
            registry.async_remove(entity.entity_id)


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
