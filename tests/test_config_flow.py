"""Config flow tests."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_SSDP, SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.yamaha_np560.const import CONF_SERIAL, DOMAIN

from .conftest import DESC_URL, HOST
from .fake_device import DESC_XML


def _ssdp(model: str = "CRX-N560D", serial: str | None = "SER123", location: str | None = None):
    upnp = {"modelName": model, "friendlyName": "Living Room"}
    if serial:
        upnp["serialNumber"] = serial
    return SsdpServiceInfo(
        ssdp_usn="uuid:1",
        ssdp_st="urn:schemas-upnp-org:device:MediaRenderer:1",
        ssdp_location=f"http://{HOST}:8080/MediaRenderer/desc.xml" if location is None else location,
        upnp=upnp,
    )


async def test_user_flow(hass: HomeAssistant, device) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with patch("custom_components.yamaha_np560.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: f" {HOST} "}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: HOST, CONF_SERIAL: "SER123"}


async def test_user_flow_already_configured(hass: HomeAssistant, device, entry) -> None:
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})

    aioclient_mock.get(DESC_URL, status=500)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text="<root xmlns='urn:schemas-upnp-org:device-1-0'/>")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text=DESC_XML.replace("CRX-N560D", "RX-V6A"))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "no_np_device"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text=DESC_XML.replace("<serialNumber>SER123</serialNumber>", ""))
    with patch("custom_components.yamaha_np560.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SERIAL] == HOST  # falls back to the host


async def test_user_flow_unknown_error(hass: HomeAssistant, device) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with patch(
        "custom_components.yamaha_np560.config_flow.NetworkPlayerFlowHandler._async_get_device_info",
        side_effect=RuntimeError("boom"),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "unknown"}


async def test_ssdp_flow(hass: HomeAssistant, device) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_SSDP}, data=_ssdp()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    with patch("custom_components.yamaha_np560.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: HOST, CONF_SERIAL: "SER123"}


async def test_ssdp_aborts(hass: HomeAssistant, device, entry) -> None:
    for info, reason in (
        (_ssdp(model="Other"), "no_np_device"),
        (_ssdp(serial=None), "no_serial"),
        (_ssdp(location="not a url"), "cannot_connect"),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_SSDP}, data=info
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == reason

    entry.add_to_hass(hass)
    with patch("custom_components.yamaha_np560.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_SSDP}, data=_ssdp(location="http://10.0.0.9/x.xml")
        )
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "10.0.0.9"  # discovery updates the address


async def test_reconfigure(hass: HomeAssistant, device, entry) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    with patch("custom_components.yamaha_np560.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_errors_and_wrong_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, entry
) -> None:
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    aioclient_mock.get(DESC_URL, status=500)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["errors"] == {"base": "cannot_connect"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(DESC_URL, text=DESC_XML.replace("SER123", "OTHER"))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: HOST})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
