"""Diagnostics for the Yamaha NP560."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import CONF_SERIAL
from .coordinator import YamahaNP560ConfigEntry

TO_REDACT = {
    CONF_HOST,
    CONF_SERIAL,
    "title",
    "unique_id",
    "serial_number",
    "mac_address",
    "ip_address",
    "subnet_mask",
    "default_gateway",
    "dns_server_1",
    "dns_server_2",
    "udn",
    "upc",
    "mac_filter_addresses",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: YamahaNP560ConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "data": async_redact_data(coordinator.data, TO_REDACT),
        "last_update_success": coordinator.last_update_success,
    }
