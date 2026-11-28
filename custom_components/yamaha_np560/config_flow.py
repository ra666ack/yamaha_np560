"""Config flow for the Yamaha NP560."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlparse

import aiohttp

try:  # Home Assistant 2026.10+ validates with probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol  # type: ignore[no-redef,import-untyped,unused-ignore]

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.ssdp import (
    ATTR_UPNP_FRIENDLY_NAME,
    ATTR_UPNP_MODEL_NAME,
    ATTR_UPNP_SERIAL,
    SsdpServiceInfo,
)

from .const import CONF_SERIAL, DEFAULT_TIMEOUT, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _is_np560(manufacturer: str, model: str) -> bool:
    return "yamaha" in manufacturer.lower() and "n560" in model.lower()


class NetworkPlayerFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle a Network Player config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._serial: str | None = None
        self._name: str | None = None

    async def _async_get_device_info(self, host: str) -> dict[str, str]:
        """Fetch and parse the UPnP device description."""
        session = async_get_clientsession(self.hass)
        url = f"http://{host}:8080/MediaRenderer/desc.xml"
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT)
        ) as response:
            response.raise_for_status()
            content = await response.text()

        device = ET.fromstring(content).find(".//{*}device")
        if device is None:
            raise ValueError("Invalid device description")
        return {
            "manufacturer": device.findtext("{*}manufacturer", ""),
            "model": device.findtext("{*}modelName", ""),
            "serial": device.findtext("{*}serialNumber", ""),
        }

    async def _async_validate_host(
        self, host: str
    ) -> tuple[dict[str, str] | None, dict[str, str]]:
        """Connect to ``host``: returns (device info, errors)."""
        try:
            info = await self._async_get_device_info(host)
        except (aiohttp.ClientError, TimeoutError, ET.ParseError, ValueError):
            return None, {"base": "cannot_connect"}
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error connecting to %s", host)
            return None, {"base": "unknown"}
        if not _is_np560(info["manufacturer"], info["model"]):
            return None, {"base": "no_np_device"}
        return info, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow initiated by the user."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            info, errors = await self._async_validate_host(host)
            if info is not None:
                serial = info["serial"] or host
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
                return self.async_create_entry(
                    title=f"Yamaha NP560 ({host})",
                    data={CONF_HOST: host, CONF_SERIAL: serial},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_HOST): str}),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the host of an existing entry (e.g. after an address change)."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            info, errors = await self._async_validate_host(host)
            if info is not None:
                await self.async_set_unique_id(info["serial"] or host)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host}
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_HOST): str}),
                user_input or {CONF_HOST: entry.data[CONF_HOST]},
            ),
            errors=errors,
        )

    async def async_step_ssdp(
        self, discovery_info: SsdpServiceInfo
    ) -> ConfigFlowResult:
        """Handle SSDP discovery."""
        upnp = discovery_info.upnp
        if "n560" not in (upnp.get(ATTR_UPNP_MODEL_NAME) or "").lower():
            return self.async_abort(reason="no_np_device")

        self._serial = upnp.get(ATTR_UPNP_SERIAL)
        if not self._serial:
            return self.async_abort(reason="no_serial")

        self._host = urlparse(discovery_info.ssdp_location or "").hostname
        if not self._host:
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(self._serial)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host})

        self._name = upnp.get(ATTR_UPNP_FRIENDLY_NAME) or self._host
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm discovery."""
        if user_input is not None:
            return self.async_create_entry(
                title=f"Yamaha NP560 ({self._host})",
                data={CONF_HOST: self._host, CONF_SERIAL: self._serial},
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm", description_placeholders={"name": self._name or ""}
        )
