"""Base entity for the Yamaha NP560."""

from __future__ import annotations

from typing import Any, Protocol

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo, format_mac
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import NetworkPlayerApiClient
from .const import DOMAIN
from .coordinator import NetworkPlayerDataUpdateCoordinator


class NetworkPlayerEntity(CoordinatorEntity[NetworkPlayerDataUpdateCoordinator]):
    """Base class for Yamaha NP560 entities."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: NetworkPlayerDataUpdateCoordinator, unique_suffix: str
    ) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        data = coordinator.data

        self._attr_unique_id = f"{entry.entry_id}_{unique_suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=data.get("network_name") or "Yamaha NP560",
            manufacturer=data.get("manufacturer") or "Yamaha Corporation",
            model=data.get("model_name") or "CRX-N560",
            sw_version=data.get("firmware_version"),
            serial_number=data.get("serial_number"),
            configuration_url=f"http://{coordinator.host}",
        )
        if mac := data.get("mac_address"):
            self._attr_device_info["connections"] = {
                (CONNECTION_NETWORK_MAC, format_mac(mac))
            }

    @property
    def api(self) -> NetworkPlayerApiClient:
        return self.coordinator.api_client

    def _value(self, key: str, default: Any = None) -> Any:
        return self.coordinator.data.get(key, default)


def remote_device_info(coordinator: NetworkPlayerDataUpdateCoordinator) -> DeviceInfo:
    """The "Remote control" device: groups the remote entity and its key buttons."""
    entry = coordinator.config_entry
    main = entry.unique_id or entry.entry_id
    name = coordinator.data.get("network_name") or "Yamaha NP560"
    return DeviceInfo(
        identifiers={(DOMAIN, f"{main}_remote")},
        name=f"{name} Remote control",
        manufacturer=coordinator.data.get("manufacturer") or "Yamaha Corporation",
        model="Remote control ZG70420",
        via_device=(DOMAIN, main),
    )


class _HasCoordinator(Protocol):
    coordinator: NetworkPlayerDataUpdateCoordinator


class StandbyLockedMixin:
    """Keep showing the last known state in standby, but refuse changes.

    Must come first in the base-class list. Entities call ``_require_power()``
    before sending a command.
    """

    def _require_power(self: _HasCoordinator) -> None:
        if self.coordinator.data.get("power") != "on":
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="power_on_required",
            )


class PowerRequiredMixin:
    """Mark the entity unavailable while the player is in standby.

    Must come first in the base-class list.
    """

    coordinator: NetworkPlayerDataUpdateCoordinator

    @property
    def available(self) -> bool:
        available: bool = super().available  # type: ignore[misc]
        return available and self.coordinator.data.get("power") == "on"
